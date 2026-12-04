"""Previews of every e-mail the shop sends, rendered with a real recent order and never sent."""
import copy

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.urls import reverse

from orders.models import Order

from .models import Notification
from .notifications import InlineSiteVisualEmail, _attach_inline_site_visuals, _email_body, _email_context, _money

ORDER_PREVIEWS = [
    # slug, label, audience, kind, status override, title, message
    ("commande-recue", "Commande reçue, paiement en attente", "CUSTOMER", "ORDER_RECEIVED", "PENDING",
     "Commande reçue · {number}", "Nous avons reçu ta commande. Le paiement reste à confirmer pour le moment."),
    ("paiement-confirme", "Paiement confirmé", "CUSTOMER", "PAYMENT_CONFIRMED", "PAID",
     "Paiement confirmé · {number}", "Le paiement de {total} a été confirmé pour la commande {number}. Ta commande va être préparée."),
    ("en-preparation", "Commande en préparation", "CUSTOMER", "ORDER_STATUS", "PROCESSING",
     "Commande en préparation · {number}", "Le statut de ta commande est maintenant : En préparation."),
    ("prete", "Commande prête", "CUSTOMER", "ORDER_STATUS", "READY",
     "Commande prête à remettre · {number}", "Le statut de ta commande est maintenant : Prête à remettre."),
    ("terminee", "Commande remise ou livrée", "CUSTOMER", "ORDER_STATUS", "COMPLETED",
     "Commande terminée · {number}", "Le statut de ta commande est maintenant : Terminée."),
    ("suivi-livraison", "Suivi de livraison", "CUSTOMER", "DELIVERY_UPDATED", None,
     "Suivi de livraison disponible · {number}", "La référence de suivi de ta commande est : {tracking}."),
    ("annulee", "Commande annulée", "CUSTOMER", "ORDER_CANCELLED", "CANCELLED",
     "Commande annulée · {number}", "La commande {number} a été annulée par l'équipe WESKA INK. Motif : exemple de motif. Si un paiement a déjà été débité, contacte-nous en indiquant ce numéro."),
    ("gestion-nouvelle-commande", "Alerte équipe : nouvelle commande", "STAFF", "ORDER_RECEIVED", None,
     "Nouvelle commande en ligne · {number}", "Une nouvelle commande en ligne de {total} attend son paiement."),
]
ACCOUNT_PREVIEWS = [
    ("verification", "Confirmation du compte"),
    ("mot-de-passe-oublie", "Mot de passe oublié"),
    ("changement-email", "Changement d'adresse e-mail"),
    ("alerte-securite", "Alerte de sécurité (mot de passe modifié)"),
]


def sample_order():
    """Most recent online order with items, or any order; None on an empty shop."""
    orders = Order.objects.select_related("customer").prefetch_related("items", "status_history")
    return orders.filter(channel=Order.Channel.WEB, items__isnull=False).first() or orders.filter(items__isnull=False).first()


def preview_list(order):
    entries = [{"slug": slug, "label": label, "group": "Commandes", "available": order is not None} for slug, label, *_ in ORDER_PREVIEWS]
    entries += [{"slug": slug, "label": label, "group": "Compte client", "available": True} for slug, label in ACCOUNT_PREVIEWS]
    return entries


ACCOUNT_SUBJECTS = {
    "verification": "Confirme ton adresse e-mail · WESKA INK",
    "mot-de-passe-oublie": "Réinitialise ton mot de passe · WESKA INK",
    "changement-email": "Confirme ta nouvelle adresse e-mail · WESKA INK",
    "alerte-securite": "Ton mot de passe a été modifié · WESKA INK",
}
ACCOUNT_TEMPLATES = {
    "verification": ("emails/account_verification.html", "emails/account_verification.txt"),
    "mot-de-passe-oublie": ("emails/password_reset.html", "customer_portal/password_reset_email.txt"),
    "changement-email": ("emails/email_change.html", "emails/email_change.txt"),
    "alerte-securite": ("emails/security_notice.html", "emails/security_notice.txt"),
}


def preview_slugs():
    return [slug for slug, *_ in ORDER_PREVIEWS] + [slug for slug, _ in ACCOUNT_PREVIEWS]


def _order_notification(slug, order):
    for entry_slug, _, audience, kind, status, title, message in ORDER_PREVIEWS:
        if entry_slug != slug:
            continue
        shown = copy.copy(order)
        if status:
            shown.status = status
        if kind == "DELIVERY_UPDATED":
            shown.fulfillment = Order.Fulfillment.DELIVERY
            shown.tracking_reference = shown.tracking_reference or "GY-000000"
        values = {"number": shown.number, "total": _money(shown.total_cents), "tracking": shown.tracking_reference or "GY-000000"}
        path = reverse("backoffice:order_detail" if audience == "STAFF" else "customer_portal:order_detail", kwargs={"number": shown.number})
        notification = Notification(audience=audience, kind=kind, order=shown, title=title.format(**values), message=message.format(**values), target_path=path)
        notification.created_at = shown.created_at
        return notification
    return None


def _account_context(slug, order):
    site = settings.WESKA_SITE_URL.rstrip("/")
    first_name = (order.customer.full_name.split()[0] if order and order.customer_id and order.customer.full_name else "Awa")
    customer = type("PreviewUser", (), {"first_name": first_name, "email": "client@example.com", "get_username": lambda self: "client@example.com"})()
    if slug == "verification":
        return {"user": customer, "verification_url": f"{site}/mon-compte/verification/exemple/"}
    if slug == "mot-de-passe-oublie":
        scheme, _, domain = site.partition("://")
        return {"user": customer, "email": customer.email, "protocol": scheme, "domain": domain, "site_name": "WESKA INK", "uid": "exemple", "token": "exemple"}
    if slug == "changement-email":
        return {"user": customer, "new_email": "nouvelle.adresse@example.com", "confirm_url": f"{site}/mon-compte/profil/confirmer-e-mail/exemple/"}
    if slug == "alerte-securite":
        return {
            "user": customer, "subject": "Ton mot de passe a été modifié",
            "message": "Le mot de passe de ton espace client WESKA INK vient d'être modifié. Si c'est bien toi, tu n'as rien à faire.",
            "action_url": f"{site}{reverse('customer_portal:password_reset')}", "action_label": "Sécuriser mon compte",
            "contact_url": f"{site}{reverse('contact')}",
        }
    return None


def render_preview(slug, order, user):
    """HTML of one e-mail, or None for an unknown slug or an order e-mail without any order."""
    if slug in {entry[0] for entry in ORDER_PREVIEWS}:
        if order is None:
            return None
        return render_to_string("emails/notification.html", _email_context(_order_notification(slug, order)))
    context = _account_context(slug, order)
    if context is None:
        return None
    return render_to_string(ACCOUNT_TEMPLATES[slug][0], context)


def build_preview_email(slug, order, to, cc=(), subject_suffix=""):
    """The message the shop would send for ``slug`` (same templates, text part and inline images)."""
    if slug in {entry[0] for entry in ORDER_PREVIEWS}:
        if order is None:
            return None
        notification = _order_notification(slug, order)
        context = _email_context(notification)
        message = InlineSiteVisualEmail(
            subject=f"{notification.title}{subject_suffix}"[:200], body=_email_body(context),
            from_email=settings.DEFAULT_FROM_EMAIL, to=list(to), cc=list(cc),
        )
        message.attach_alternative(render_to_string("emails/notification.html", context), "text/html")
        _attach_inline_site_visuals(message, context)
    else:
        context = _account_context(slug, order)
        if context is None:
            return None
        html_template, text_template = ACCOUNT_TEMPLATES[slug]
        message = EmailMultiAlternatives(
            subject=f"{ACCOUNT_SUBJECTS[slug]}{subject_suffix}"[:200], body=render_to_string(text_template, context),
            from_email=settings.DEFAULT_FROM_EMAIL, to=list(to), cc=list(cc),
        )
        message.attach_alternative(render_to_string(html_template, context), "text/html")
    message.encoding = "utf-8"
    return message
