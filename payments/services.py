"""Stripe Checkout integration (Checkout Sessions with ``ui_mode="custom"``: the Payment Element
is shown on the WESKA INK payment page, Stripe keeps the card data in its own iframes).

Invariants kept by this module:
- the amount charged is always recomputed from the order stored server-side;
- every webhook event is processed at most once (``PaymentEvent.provider_event_id`` is unique);
- an event that cannot be matched to an order answers 200 so Stripe stops retrying, and any
  money received without a matching order raises a "payment to reconcile" alert for the team;
- refunds use an idempotency key derived from the order, so a retried request never refunds twice.
"""
import logging
from datetime import timedelta

import stripe
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from inventory.services import consume_order_reservations, extend_order_reservations, release_order_reservations
from orders.models import Order, OrderStatusHistory

from .models import Payment, PaymentEvent

logger = logging.getLogger(__name__)

# Stripe requires a Checkout Session to live at least 30 minutes.
CHECKOUT_SESSION_MINUTES = 35
# Stock stays reserved a little longer than the session, so a late payment still finds it.
RESERVATION_MARGIN_MINUTES = 10


def _stripe_client():
    stripe.api_key = settings.STRIPE_SECRET_KEY
    return stripe


def create_checkout_session(order, request):
    """Return the client secret of a Stripe Checkout Session for a pending web order.

    Returns ``None`` if Stripe is not configured. An open session is reused. Otherwise a new one
    is created with an attempt-specific idempotency key, so a failed attempt can be retried.
    The secret only lets the browser render and confirm this session's Payment Element.
    """
    if not settings.STRIPE_SECRET_KEY:
        return None
    if order.status != Order.Status.PENDING:
        raise ValidationError("Cette commande n'attend plus de paiement.")
    now = timezone.now()
    open_payment = (
        order.payments.filter(provider="stripe", status=Payment.Status.CREATED, expires_at__gt=now + timedelta(minutes=2))
        .exclude(client_secret="")
        .order_by("-created_at")
        .first()
    )
    if open_payment:
        return open_payment.client_secret
    order.payments.filter(provider="stripe", status=Payment.Status.CREATED, expires_at__lte=now).update(status=Payment.Status.FAILED)

    expires_at = now + timedelta(minutes=CHECKOUT_SESSION_MINUTES)
    if not extend_order_reservations(order, expires_at + timedelta(minutes=RESERVATION_MARGIN_MINUTES)):
        raise ValidationError("La réservation de stock de cette commande a expiré. Merci de refaire ton panier.")

    client = _stripe_client()
    line_items = [{
        "price_data": {"currency": "eur", "product_data": {"name": item.product_name, "metadata": {"sku": item.sku}}, "unit_amount": item.unit_price_cents},
        "quantity": item.quantity,
    } for item in order.items.all()]
    if order.shipping_cents:
        line_items.append({"price_data": {"currency": "eur", "product_data": {"name": "Livraison"}, "unit_amount": order.shipping_cents}, "quantity": 1})
    attempt = order.payments.filter(provider="stripe").count() + 1
    discounts = []
    if order.discount_cents:
        # One-off coupon for exactly the discount stored on the order, so Stripe charges order.total_cents.
        coupon = client.Coupon.create(
            amount_off=order.discount_cents, currency="eur", duration="once",
            name=f"Code {order.promo_code_label}" if order.promo_code_label else "Réduction",
            idempotency_key=f"weska-coupon-{order.number}-{attempt}",
        )
        discounts = [{"coupon": coupon["id"]}]
    extra = {"discounts": discounts} if discounts else {}
    checkout = client.checkout.Session.create(
        **extra,
        mode="payment",
        line_items=line_items,
        customer_email=order.customer.email if order.customer_id and order.customer.email else None,
        expires_at=int(expires_at.timestamp()),
        payment_method_types=["card"],
        ui_mode="custom",
        return_url=request.build_absolute_uri(reverse("orders:confirmation", args=[order.number])) + "?session_id={CHECKOUT_SESSION_ID}",
        metadata={"order_number": order.number},
        payment_intent_data={"metadata": {"order_number": order.number}},
        idempotency_key=f"weska-checkout-{order.number}-{attempt}",
    )
    Payment.objects.create(
        order=order, provider="stripe", external_id=checkout.id, amount_cents=order.total_cents,
        client_secret=checkout.client_secret, expires_at=expires_at,
    )
    return checkout.client_secret


def refund_order_payment(order, reason=""):
    """Refund the Stripe payment of ``order`` in full and return the refund id.

    Safe to call again after a failure: Stripe deduplicates on the idempotency key.
    """
    payment = order.payments.filter(provider="stripe", status__in=[Payment.Status.PAID, Payment.Status.REFUNDED]).order_by("-created_at").first()
    if payment is None:
        raise ValidationError("Aucun paiement Stripe confirmé n'est associé à cette commande.")
    if payment.status == Payment.Status.REFUNDED and payment.refund_external_id:
        return payment.refund_external_id
    if not settings.STRIPE_SECRET_KEY:
        raise ValidationError("Stripe n'est pas configuré : le remboursement en ligne est impossible.")
    client = _stripe_client()
    payment_intent = payment.payment_intent_id
    if not payment_intent:
        session = client.checkout.Session.retrieve(payment.external_id)
        payment_intent = session.get("payment_intent") if hasattr(session, "get") else session.payment_intent
    if not payment_intent:
        raise ValidationError("Le paiement Stripe de cette commande est introuvable ; rembourse-le depuis le tableau de bord Stripe.")
    try:
        refund = client.Refund.create(
            payment_intent=payment_intent,
            amount=payment.amount_cents,
            reason="requested_by_customer",
            metadata={"order_number": order.number, "motif": (reason or "")[:450]},
            idempotency_key=f"weska-refund-{order.number}",
        )
    except stripe.StripeError as error:
        logger.exception("Stripe refund failed for order %s", order.number)
        raise ValidationError(f"Stripe a refusé le remboursement : {getattr(error, 'user_message', None) or 'erreur inconnue'}.") from error
    Payment.objects.filter(pk=payment.pk).update(
        status=Payment.Status.REFUNDED, payment_intent_id=payment_intent,
        refund_external_id=refund["id"], refunded_at=timezone.now(),
    )
    return refund["id"]


def _event_summary(event, event_obj):
    return {
        "id": event["id"],
        "type": event["type"],
        "data": {"object": {key: event_obj.get(key) for key in ("id", "metadata", "amount_total", "currency", "payment_status", "expires_at", "payment_intent")}},
    }


def _money(cents):
    return f"{(cents or 0) / 100:.2f} €".replace(".", ",")


@transaction.atomic
def process_stripe_event(event):
    """Apply a verified Stripe event. Returns True when the event changed an order."""
    event_obj = event["data"]["object"]
    record, _ = PaymentEvent.objects.get_or_create(
        provider_event_id=event["id"],
        defaults={"event_type": event["type"], "payload": _event_summary(event, event_obj)},
    )
    record = PaymentEvent.objects.select_for_update().get(pk=record.pk)
    if record.processed_at:
        return False

    def finish(error=""):
        record.processing_error = error
        record.processed_at = timezone.now()
        record.save(update_fields=["processing_error", "processed_at"])
        return not error

    from backoffice.notifications import notify_order_status, notify_payment_attention, notify_payment_confirmed

    metadata = event_obj.get("metadata") or {}
    order_number = metadata.get("order_number")

    if event["type"] == "checkout.session.completed":
        if event_obj.get("payment_status") != "paid":
            return finish("Session terminée sans paiement confirmé : aucune action.")
        order = Order.objects.select_for_update().filter(number=order_number).first() if order_number else None
        if order is None:
            reason = "Paiement Stripe reçu sans commande WESKA INK correspondante."
            notify_payment_attention(
                event_key=f"stripe-orphan:{event['id']}",
                title="Paiement Stripe à rapprocher",
                message=f"{reason} Session {event_obj.get('id')}, montant {_money(event_obj.get('amount_total'))}. Vérifie-le dans Stripe et rembourse-le si besoin.",
            )
            return finish(reason)
        payment_intent = event_obj.get("payment_intent") or ""
        if event_obj.get("amount_total") != order.total_cents or (event_obj.get("currency") or "eur").lower() != "eur":
            reason = "Le montant ou la devise de la session Stripe ne correspond pas à la commande."
            notify_payment_attention(
                event_key=f"stripe-mismatch:{event['id']}", order=order,
                title=f"Paiement à rapprocher · {order.number}",
                message=f"{reason} Reçu {_money(event_obj.get('amount_total'))} {event_obj.get('currency')}, attendu {_money(order.total_cents)}.",
            )
            return finish(reason)
        if order.status == Order.Status.PENDING:
            consume_order_reservations(order, order.channel)
            order.status = Order.Status.PAID
            order.payment_method = "CARD"
            order.save(update_fields=["status", "payment_method", "updated_at"])
            OrderStatusHistory.objects.create(order=order, old_status=Order.Status.PENDING, new_status=order.status, note="Paiement confirmé par Stripe.")
            notify_payment_confirmed(order, event_key=f"stripe-payment:{event['id']}")
        elif order.status != Order.Status.PAID:
            reason = f"Paiement reçu pour une commande au statut « {order.get_status_display()} » : rapprochement manuel requis."
            notify_payment_attention(
                event_key=f"stripe-late-payment:{event['id']}", order=order,
                title=f"Paiement à rapprocher · {order.number}",
                message=(
                    f"{reason} Le client a payé {_money(order.total_cents)} (paiement {payment_intent or event_obj.get('id')}). "
                    "Rembourse-le depuis Stripe ou réactive la commande si le stock le permet."
                ),
            )
            Payment.objects.filter(order=order, provider="stripe", external_id=event_obj.get("id")).update(status=Payment.Status.PAID, payment_intent_id=payment_intent)
            return finish(reason)
        Payment.objects.filter(order=order, provider="stripe", external_id=event_obj.get("id")).update(status=Payment.Status.PAID, payment_intent_id=payment_intent)
        return finish()

    if event["type"] == "checkout.session.expired":
        Payment.objects.filter(provider="stripe", external_id=event_obj.get("id"), status=Payment.Status.CREATED).update(status=Payment.Status.FAILED)
        order = Order.objects.select_for_update().filter(number=order_number, status=Order.Status.PENDING).first() if order_number else None
        # Another session may still be open for the same order (payment retried): only the
        # last open session expiring cancels the order.
        if order and not order.payments.filter(provider="stripe", status=Payment.Status.CREATED, expires_at__gt=timezone.now()).exists():
            release_order_reservations(order)
            order.status = Order.Status.CANCELLED
            order.save(update_fields=["status", "updated_at"])
            history = OrderStatusHistory.objects.create(order=order, old_status=Order.Status.PENDING, new_status=order.status, note="Session de paiement expirée.")
            notify_order_status(order, history, event_key=f"stripe-expired:{event['id']}")
        return finish()

    finish(f"Type d'événement « {event['type']} » non traité : ignoré.")
    return False
