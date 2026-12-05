import hashlib
import logging
from datetime import timedelta
from email.mime.image import MIMEImage
from pathlib import Path
from urllib.parse import urljoin

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.mail import EmailMultiAlternatives
from django.db import transaction
from django.db.models import Q
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from orders.progress import order_steps

from .models import Notification

logger = logging.getLogger(__name__)
MAX_EMAIL_ATTEMPTS = 8
# Délai minimal avant la tentative suivante, selon le nombre de tentatives déjà faites : une panne
# de messagerie de plusieurs heures (blocage SMTP, maintenance) ne fait pas perdre l'e-mail.
EMAIL_RETRY_DELAYS = [timedelta(0), timedelta(minutes=2), timedelta(minutes=10), timedelta(minutes=30),
                      timedelta(hours=1), timedelta(hours=3), timedelta(hours=6), timedelta(hours=12)]
SENDING_TIMEOUT = timedelta(minutes=10)


class InlineSiteVisualEmail(EmailMultiAlternatives):
    """Keep inline product visuals related to the HTML alternative."""

    mixed_subtype = "related"


def _money(cents):
    return f"{cents / 100:,.2f} €".replace(",", " ").replace(".", ",")


def _customer_email(order):
    if not order.customer_id:
        return ""
    return order.customer.email or (order.customer.user.email if order.customer.user_id else "")


def _attach_inline_site_visuals(email, context):
    attached = set()
    image_dir = Path(settings.BASE_DIR) / "static" / "images" / "email"
    image_items = list(context["order_items"])
    if context.get("product_visual"):
        image_items.append(context["product_visual"])
    for item in image_items:
        image_name = item.get("inline_image_name")
        if not image_name or image_name in attached:
            continue
        image_path = image_dir / f"{image_name}.png"
        if not image_path.is_file():
            continue
        image = MIMEImage(image_path.read_bytes(), _subtype="png", name=f"{image_name}.png")
        image.add_header("Content-ID", f"<{item['image_cid']}>")
        image.add_header("Content-Disposition", "inline", filename=f"{image_name}.png")
        email.attach(image)
        attached.add(image_name)


def _create_notification(*, event_key, audience, kind, title, message, target_path, order=None, product=None, recipient_user=None, recipient_email="", reply_to=""):
    if recipient_user is None and not recipient_email:
        return None
    identity = f"user:{recipient_user.pk}" if recipient_user else f"email:{recipient_email.strip().casefold()}"
    dedupe_key = hashlib.sha256(f"{audience}:{event_key}:{identity}".encode("utf-8")).hexdigest()
    notification, created = Notification.objects.get_or_create(
        dedupe_key=dedupe_key,
        defaults={
            "audience": audience,
            "kind": kind,
            "title": title,
            "message": message,
            "target_path": target_path,
            "order": order,
            "product": product,
            "recipient_user": recipient_user,
            "recipient_email": recipient_email.strip(),
            "reply_to": reply_to.strip(),
        },
    )
    if created and notification.recipient_email and settings.WESKA_EMAIL_DELIVERY == "immediate":
        # In "worker" mode the background scheduler sends it within a minute, so requests
        # (checkout, Stripe webhook) never wait on the mail server.
        transaction.on_commit(lambda notification_id=notification.pk: deliver_notification_email(notification_id))
    return notification


def _email_context(notification):
    order = notification.order if notification.order_id else None
    items = []
    if order:
        order_items = order.items.select_related("product").prefetch_related("product__images")
        for item in order_items:
            product = item.product
            image_field = product.image if product and product.image else None
            image_alt = product.name if product else item.product_name
            if not image_field and product:
                first_gallery_image = next(iter(product.images.all()), None)
                if first_gallery_image:
                    image_field = first_gallery_image.image
                    image_alt = first_gallery_image.alt_text or product.name
            image_context = _product_image_context(product, image_field, image_alt) if product else {
                "image_url": "", "image_alt": image_alt, "inline_image_name": "", "image_cid": "",
            }
            items.append({
                "name": item.product_name,
                "quantity": item.quantity,
                "line_total": _money(item.line_total_cents),
                **image_context,
            })
    low_stock = notification.kind == Notification.Kind.LOW_STOCK and bool(notification.product_id)
    product_visual = None
    if (not order or low_stock) and notification.product_id:
        product_visual = {
            "name": notification.product.name,
            "sku": notification.product.sku,
            **_product_image_context(notification.product),
        }
    stock_figures = []
    if low_stock:
        stock = getattr(notification.product, "stock", None)
        if stock is not None:
            stock_figures = [
                ("Disponible", stock.available, stock.available <= stock.alert_threshold),
                ("Seuil d'alerte", stock.alert_threshold, False),
                ("En stock", stock.quantity_on_hand, False),
                ("Réservé", stock.quantity_reserved, False),
            ]
    site_url = settings.WESKA_SITE_URL.rstrip("/")
    customer_facing = notification.audience == Notification.Audience.CUSTOMER
    headline = _headline(notification, order) if customer_facing else _strip_order_number(notification.title, order)
    if stock_figures:
        available = stock_figures[0][1]
        headline = f"{notification.product.name} : plus que {available} disponible{'s' if available > 1 else ''}." if available > 0 else f"{notification.product.name} est en rupture."
    return {
        "headline": headline,
        "steps": order_steps(order) if order and customer_facing and notification.kind in STEP_KINDS else [],
        "pickup_instructions": settings.WESKA_PICKUP_INSTRUCTIONS,
        "customer_facing": customer_facing,
        "contact_url": f"{site_url}{reverse('contact')}",
        "notification": notification,
        "order": order,
        "order_items": items,
        "product_visual": product_visual,
        "show_order_summary": bool(order) and notification.kind not in (Notification.Kind.CREDIT_NOTE_ISSUED, Notification.Kind.LOW_STOCK),
        "low_stock": low_stock,
        "stock_figures": stock_figures,
        "subtotal_display": _money(order.subtotal_cents) if order else "",
        "discount_display": _money(order.discount_cents) if order else "",
        "shipping_display": _money(order.shipping_cents) if order else "",
        "total_display": _money(order.total_cents) if order else "",
        "target_url": f"{site_url}{notification.target_path}" if notification.target_path else "",
        "site_url": site_url,
    }


STEP_KINDS = {Notification.Kind.ORDER_RECEIVED, Notification.Kind.PAYMENT_CONFIRMED, Notification.Kind.ORDER_STATUS, Notification.Kind.DELIVERY_UPDATED}


def _strip_order_number(title, order):
    """Staff titles end with " · <number>"; the e-mail already shows the number above the title."""
    suffix = f" · {order.number}" if order else ""
    return title[: -len(suffix)] if suffix and title.endswith(suffix) else title


def _headline(notification, order):
    """Short, warm title for customer e-mails; the subject line keeps the order number."""
    kind = notification.kind
    if kind == Notification.Kind.PAYMENT_CONFIRMED:
        return "Merci, ta commande est confirmée."
    if kind == Notification.Kind.ORDER_RECEIVED:
        return "Ta commande est bien reçue." if order and order.status != order.Status.PENDING else "Ta commande attend son paiement."
    if kind == Notification.Kind.ORDER_CANCELLED:
        return "Ta commande a été annulée."
    if kind == Notification.Kind.ORDER_REFUNDED:
        return "Ton remboursement est en route."
    if kind == Notification.Kind.DELIVERY_UPDATED:
        return "Ton colis est en route."
    if kind == Notification.Kind.INVOICE_ISSUED:
        return "Ta facture est disponible."
    if kind == Notification.Kind.CREDIT_NOTE_ISSUED:
        return "Ton avoir est disponible."
    if order and kind == Notification.Kind.ORDER_STATUS:
        delivery = order.fulfillment == order.Fulfillment.DELIVERY
        return {
            order.Status.PROCESSING: "Ta commande est en préparation.",
            order.Status.READY: "Ta commande est prête à partir." if delivery else "Ta commande t'attend.",
            order.Status.COMPLETED: "Ta commande est livrée. Belle pose !" if delivery else "Ta commande est remise. Belle pose !",
        }.get(order.status, notification.title)
    return notification.title


def _product_image_context(product, image_field=None, image_alt=None):
    image_alt = image_alt or product.name
    try:
        image_url = image_field.url if image_field else ""
    except (ValueError, AttributeError):
        image_url = ""
    inline_image_name = ""
    image_cid = ""
    if image_url and not image_url.startswith(("http://", "https://")):
        image_url = urljoin(f"{settings.WESKA_SITE_URL.rstrip('/')}/", image_url.lstrip("/"))
    # No photo: the e-mail shows no picture rather than an illustration passed off as the product.
    return {
        "image_url": image_url,
        "image_alt": image_alt,
        "inline_image_name": inline_image_name,
        "image_cid": image_cid,
    }


def _order_product_summary(order):
    products = [
        f"{item.quantity} × {item.product_name} ({item.sku})" if item.sku else f"{item.quantity} × {item.product_name}"
        for item in order.items.all()
    ]
    return ", ".join(products) or "aucun article"


def _cancellation_actor(history):
    actor = getattr(history, "actor", None)
    if actor:
        name = actor.get_full_name().strip() or actor.get_username()
        return name
    note = (history.note or "").casefold()
    if "stripe" in note or "paiement" in note or "session" in note:
        return "l'automatisation de paiement Stripe"
    return "l'automatisation WESKA INK"


def _email_body(context):
    return render_to_string("emails/notification.txt", context)


def deliver_notification_email(notification_id):
    now = timezone.now()
    with transaction.atomic():
        notification = Notification.objects.select_for_update().filter(pk=notification_id).first()
        if not notification or not notification.recipient_email:
            return False
        if notification.email_status == Notification.EmailStatus.SENT or notification.email_attempts >= MAX_EMAIL_ATTEMPTS:
            return False
        if notification.email_status == Notification.EmailStatus.SENDING and notification.email_last_attempt_at and notification.email_last_attempt_at > now - SENDING_TIMEOUT:
            return False
        notification.email_status = Notification.EmailStatus.SENDING
        notification.email_attempts += 1
        notification.email_last_attempt_at = now
        notification.email_error = ""
        notification.save(update_fields=["email_status", "email_attempts", "email_last_attempt_at", "email_error"])

    try:
        context = _email_context(notification)
        message = InlineSiteVisualEmail(
            subject=notification.title[:180],
            body=_email_body(context),
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[notification.recipient_email],
            reply_to=[notification.reply_to] if notification.reply_to else None,
        )
        message.encoding = "utf-8"
        message.attach_alternative(render_to_string("emails/notification.html", context), "text/html")
        _attach_inline_site_visuals(message, context)
        sent_count = message.send(fail_silently=False)
        if sent_count != 1:
            raise RuntimeError("Le serveur e-mail n'a confirmé aucun envoi.")
    except Exception as error:  # keep order/payment requests healthy if SMTP is down
        logger.exception("Notification email %s could not be sent", notification.pk)
        Notification.objects.filter(pk=notification.pk).update(
            email_status=Notification.EmailStatus.FAILED,
            email_error=str(error)[:4000],
        )
        if notification.email_attempts >= MAX_EMAIL_ATTEMPTS and notification.kind != Notification.Kind.OPERATIONS_ALERT:
            notify_operations_alert(
                event_key=f"email-exhausted:{notification.pk}",
                title="E-mail non distribué",
                message=(
                    f"L'e-mail « {notification.title} » destiné à {notification.recipient_email} a échoué "
                    f"{MAX_EMAIL_ATTEMPTS} fois et ne sera plus relancé automatiquement. Dernière erreur : {str(error)[:300]}"
                ),
                email_staff=False,
            )
        return False

    Notification.objects.filter(pk=notification.pk).update(
        email_status=Notification.EmailStatus.SENT,
        email_sent_at=timezone.now(),
        email_error="",
    )
    return True


def _team_emails():
    return [email.strip() for email in getattr(settings, "WESKA_ADMIN_EMAILS", []) if email.strip()]


def retry_pending_notification_emails(limit=100):
    now = timezone.now()
    if _team_emails():
        # Alerts queued for a staff account's personal address before the team
        # mailbox rule existed stay in the app and are never e-mailed.
        Notification.objects.filter(
            audience=Notification.Audience.STAFF, recipient_user__isnull=False, recipient_email__gt="",
        ).exclude(email_status=Notification.EmailStatus.SENT).update(recipient_email="", email_status=Notification.EmailStatus.PENDING, email_error="")
    stale_sending = Q(email_status=Notification.EmailStatus.SENDING, email_last_attempt_at__lte=now - SENDING_TIMEOUT)
    pending = Notification.objects.filter(recipient_email__gt="", email_attempts__lt=MAX_EMAIL_ATTEMPTS).filter(
        Q(email_status__in=[Notification.EmailStatus.PENDING, Notification.EmailStatus.FAILED]) | stale_sending
    ).order_by("created_at", "pk")
    ids = [
        pk for pk, attempts, last_attempt in pending.values_list("pk", "email_attempts", "email_last_attempt_at")
        if last_attempt is None or last_attempt <= now - EMAIL_RETRY_DELAYS[min(attempts, len(EMAIL_RETRY_DELAYS) - 1)]
    ][:limit]
    sent = sum(1 for notification_id in ids if deliver_notification_email(notification_id))
    return sent, len(ids)


def _notify_staff(*, event_key, kind, title, message, target_path, order=None, product=None, permission="orders.view_order", email_staff=True, reply_to=""):
    User = get_user_model()
    seen_emails = set()
    team_emails = _team_emails()
    # When a team mailbox is configured, staff e-mails go there only: the
    # personal addresses of staff accounts keep the in-app notification but
    # receive no e-mail. Without a team mailbox, accounts are the fallback so
    # that alerts never disappear silently.
    email_accounts = email_staff and not team_emails
    for user in User.objects.filter(is_active=True, is_staff=True).iterator():
        if not (user.is_superuser or user.has_perm(permission)):
            continue
        email = user.email.strip() if email_accounts else ""
        if email:
            seen_emails.add(email.casefold())
        _create_notification(
            event_key=event_key,
            audience=Notification.Audience.STAFF,
            kind=kind,
            title=title,
            message=message,
            target_path=target_path,
            order=order,
            product=product,
            recipient_user=user,
            recipient_email=email,
            reply_to=reply_to,
        )

    if email_staff:
        for email in team_emails:
            if email.casefold() not in seen_emails:
                _create_notification(
                    event_key=event_key,
                    audience=Notification.Audience.STAFF,
                    kind=kind,
                    title=title,
                    message=message,
                    target_path=target_path,
                    order=order,
                    product=product,
                    recipient_email=email,
                    reply_to=reply_to,
                )


def _notify_customer(*, order, event_key, kind, title, message, target_path):
    email = _customer_email(order)
    if not email:
        return None
    return _create_notification(
        event_key=event_key,
        audience=Notification.Audience.CUSTOMER,
        kind=kind,
        title=title,
        message=message,
        target_path=target_path,
        order=order,
        recipient_user=order.customer.user if order.customer_id and order.customer.user_id else None,
        recipient_email=email,
    )


def notify_order_created(order):
    event_key = f"order:{order.pk}:created"
    customer_path = reverse("customer_portal:order_detail", kwargs={"number": order.number})
    staff_path = reverse("backoffice:order_detail", kwargs={"number": order.number})
    if order.status == order.Status.PENDING:
        customer_title = f"Commande reçue · {order.number}"
        customer_message = "Nous avons reçu ta commande. Le paiement reste à confirmer pour le moment."
        kind = Notification.Kind.ORDER_RECEIVED
        admin_title = f"Nouvelle commande en ligne · {order.number}"
        admin_message = f"Une nouvelle commande en ligne de {_money(order.total_cents)} attend son paiement."
    else:
        customer_title = f"Achat confirmé · {order.number}"
        customer_message = "Ton achat est enregistré et le paiement est confirmé. Merci pour ta commande."
        kind = Notification.Kind.PAYMENT_CONFIRMED
        admin_title = f"Nouvelle vente en caisse · {order.number}"
        admin_message = f"Une vente en caisse de {_money(order.total_cents)} a été enregistrée."
    _notify_customer(order=order, event_key=event_key, kind=kind, title=customer_title, message=customer_message, target_path=customer_path)
    _notify_staff(event_key=event_key, kind=Notification.Kind.ORDER_RECEIVED, title=admin_title, message=admin_message, target_path=staff_path, order=order)


def notify_payment_confirmed(order, event_key=None):
    event_key = event_key or f"order:{order.pk}:payment-confirmed"
    products = _order_product_summary(order)
    payment_method = order.payment_method_label or "carte bancaire"
    _notify_customer(
        order=order,
        event_key=event_key,
        kind=Notification.Kind.PAYMENT_CONFIRMED,
        title=f"Paiement confirmé · {order.number}",
        message=(
            f"Le paiement de {_money(order.total_cents)} par {payment_method} a été confirmé "
            f"pour la commande {order.number}. Articles concernés : {products}. Ta commande va être préparée."
        ),
        target_path=reverse("customer_portal:order_detail", kwargs={"number": order.number}),
    )
    _notify_staff(
        event_key=event_key,
        kind=Notification.Kind.PAYMENT_CONFIRMED,
        title=f"Paiement confirmé · {order.number}",
        message=(
            f"Le paiement de {_money(order.total_cents)} par {payment_method} a été confirmé "
            f"pour la commande {order.number}. Articles : {products}."
        ),
        target_path=reverse("backoffice:order_detail", kwargs={"number": order.number}),
        order=order,
    )


def notify_order_status(order, history, event_key=None):
    cancelled = order.status == order.Status.CANCELLED
    kind = Notification.Kind.ORDER_CANCELLED if cancelled else Notification.Kind.ORDER_STATUS
    if cancelled:
        customer_title = f"Commande annulée · {order.number}"
        actor_label = _cancellation_actor(history)
        reason = (history.note or "").strip() or "Motif non renseigné."
        reason_sentence = reason if reason.endswith((".", "!", "?")) else f"{reason}."
        products = _order_product_summary(order)
        customer_message = (
            f"La commande {order.number} a été annulée par {actor_label}. "
            f"Motif : {reason_sentence} Articles annulés : {products}. "
            "Si un paiement a déjà été débité, contacte-nous en indiquant ce numéro."
        )
        admin_title = f"Commande annulée · {order.number}"
        admin_message = (
            f"La commande {order.number} a été annulée par {actor_label}. "
            f"Motif : {reason_sentence} Articles concernés : {products}."
        )
    else:
        status = order.get_status_display().lower()
        customer_title = f"Commande {status} · {order.number}"
        customer_message = f"Le statut de ta commande est maintenant : {order.get_status_display()}."
        admin_title = f"Commande mise à jour · {order.number}"
        admin_message = f"La commande {order.number} est maintenant « {order.get_status_display()} »."
    customer_path = reverse("customer_portal:order_detail", kwargs={"number": order.number})
    staff_path = reverse("backoffice:order_detail", kwargs={"number": order.number})
    event_key = event_key or f"order:{order.pk}:status:{history.pk}"
    _notify_customer(order=order, event_key=event_key, kind=kind, title=customer_title, message=customer_message, target_path=customer_path)
    _notify_staff(
        event_key=event_key,
        kind=kind,
        title=admin_title,
        message=admin_message,
        target_path=staff_path,
        order=order,
        email_staff=cancelled,
    )


def notify_delivery_update(order):
    if not order.tracking_reference:
        return
    _notify_customer(
        order=order,
        event_key=f"order:{order.pk}:tracking:{hashlib.sha256(order.tracking_reference.encode()).hexdigest()[:16]}",
        kind=Notification.Kind.DELIVERY_UPDATED,
        title=f"Suivi de livraison disponible · {order.number}",
        message=f"La référence de suivi de ta commande est : {order.tracking_reference}.",
        target_path=reverse("customer_portal:order_detail", kwargs={"number": order.number}),
    )


def notify_invoice_issued(invoice):
    order = invoice.order
    event_key = f"invoice:{invoice.pk}:issued"
    _notify_customer(
        order=order,
        event_key=event_key,
        kind=Notification.Kind.INVOICE_ISSUED,
        title=f"Facture émise · {invoice.number}",
        message=f"La facture {invoice.number} de {_money(invoice.total_incl_tax_cents)} est disponible dans ton espace client.",
        target_path=reverse("customer_portal:invoice_pdf", kwargs={"pk": invoice.pk}),
    )
    _notify_staff(
        event_key=event_key,
        kind=Notification.Kind.INVOICE_ISSUED,
        title=f"Facture émise · {invoice.number}",
        message=f"La facture de la commande {order.number} a été émise.",
        target_path=reverse("billing:detail", kwargs={"pk": invoice.pk}),
        order=order,
        permission="billing.view_invoice",
        email_staff=False,
    )


def notify_credit_note_issued(note):
    invoice = note.invoice
    order = invoice.order
    event_key = f"credit-note:{note.pk}:issued"
    _notify_customer(
        order=order,
        event_key=event_key,
        kind=Notification.Kind.CREDIT_NOTE_ISSUED,
        title=f"Avoir émis · {note.number}",
        message=f"L'avoir {note.number} de {_money(note.amount_cents)} est disponible. Motif : {note.reason}.",
        target_path=reverse("customer_portal:credit_note_pdf", kwargs={"pk": note.pk}),
    )
    _notify_staff(
        event_key=event_key,
        kind=Notification.Kind.CREDIT_NOTE_ISSUED,
        title=f"Avoir émis · {note.number}",
        message=f"Un avoir de {_money(note.amount_cents)} a été créé pour la commande {order.number}.",
        target_path=reverse("billing:detail", kwargs={"pk": invoice.pk}),
        order=order,
        permission="billing.view_invoice",
        email_staff=False,
    )


def notify_low_stock(stock, event_key, order=None, actor=None, reason=""):
    product = stock.product
    actor = actor or (getattr(order, "created_by", None) if order else None)
    message = (
        f"Stock bas pour {product.name} ({product.sku}). "
        f"Stock physique : {stock.quantity_on_hand} ; réservé : {stock.quantity_reserved} ; "
        f"disponible : {stock.available} ; seuil d'alerte : {stock.alert_threshold}."
    )
    if order:
        channel = order.get_channel_display().lower() if hasattr(order, "get_channel_display") else order.channel.lower()
        message += f" Déclencheur : commande {order.number} ({channel})."
    elif reason:
        message += f" Motif du mouvement : {reason.strip()}."
    if actor:
        actor_name = actor.get_full_name().strip() or actor.get_username()
        message += f" Mouvement enregistré par {actor_name}."
    _notify_staff(
        event_key=event_key,
        kind=Notification.Kind.LOW_STOCK,
        title=f"Stock bas · {product.name}",
        message=message,
        target_path=reverse("inventory:list") + f"?q={product.sku}",
        order=order,
        product=product,
        permission="inventory.view_stockitem",
    )


def notify_order_refunded(order, history, refund_label):
    """Tell the customer and the team that a paid order was cancelled and refunded."""
    event_key = f"order:{order.pk}:refunded:{history.pk}"
    products = _order_product_summary(order)
    reason = (history.note or "").strip() or "Motif non renseigné."
    _notify_customer(
        order=order,
        event_key=event_key,
        kind=Notification.Kind.ORDER_REFUNDED,
        title=f"Commande annulée et remboursée · {order.number}",
        message=(
            f"La commande {order.number} ({products}) a été annulée. "
            f"Remboursement de {_money(order.total_cents)} : {refund_label}"
        ),
        target_path=reverse("customer_portal:order_detail", kwargs={"number": order.number}),
    )
    _notify_staff(
        event_key=event_key,
        kind=Notification.Kind.ORDER_REFUNDED,
        title=f"Commande remboursée · {order.number}",
        message=f"La commande {order.number} a été annulée et remboursée ({refund_label}) Motif : {reason}",
        target_path=reverse("backoffice:order_detail", kwargs={"number": order.number}),
        order=order,
    )


def notify_payment_attention(*, event_key, title, message, order=None):
    """Money moved without a matching order state: someone must reconcile it by hand."""
    target = reverse("backoffice:order_detail", kwargs={"number": order.number}) if order else reverse("backoffice:notifications")
    _notify_staff(
        event_key=event_key,
        kind=Notification.Kind.PAYMENT_ATTENTION,
        title=title,
        message=message,
        target_path=target,
        order=order,
    )


def notify_operations_alert(*, event_key, title, message, email_staff=True):
    """Technical alert for the team (failed webhook, exhausted e-mail retries, stalled jobs)."""
    _notify_staff(
        event_key=event_key,
        kind=Notification.Kind.OPERATIONS_ALERT,
        title=title,
        message=message,
        target_path=reverse("backoffice:notifications"),
        permission="orders.change_order",
        email_staff=email_staff,
    )


def notify_contact_message(contact):
    """Nouveau message du formulaire de contact : boîte de réception de la gestion et e-mail à
    l'équipe (relancé automatiquement), avec « Répondre » adressé directement au visiteur."""
    excerpt = " ".join(contact.message.split())
    _notify_staff(
        event_key=f"contact:{contact.pk}",
        kind=Notification.Kind.CONTACT_MESSAGE,
        title=f"Message de {contact.full_name} · {contact.subject_label}"[:180],
        message=f"{contact.email}{' · ' + contact.phone if contact.phone else ''}\n\n{excerpt[:1500]}",
        target_path=reverse("backoffice:contact_message", args=[contact.pk]),
        permission="core.view_contactmessage",
        reply_to=contact.email,
    )
