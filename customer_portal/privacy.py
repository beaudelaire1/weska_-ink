"""Personal-data rights (GDPR art. 15, 17 and 20) and retention.

What is kept after an erasure request, and why:
- issued invoices and credit notes keep their frozen buyer name and address: accounting
  documents must be kept for 10 years (Code de commerce, art. L123-22);
- orders keep amounts and items (accounting), but lose contact details and delivery address.
Everything else (account, profile contact details, saved addresses, preferences, notifications) is deleted.
"""
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Max, Q
from django.utils import timezone

from backoffice.models import Notification
from billing.models import Invoice
from core.models import ContactMessage
from orders.models import Customer, Order

ERASED_NAME = "Client supprimé"
OPEN_STATUSES = {Order.Status.PENDING, Order.Status.PAID, Order.Status.PROCESSING, Order.Status.READY}
# CNIL guidance: customer data may be kept 3 years after the last purchase or contact.
INACTIVE_CUSTOMER_RETENTION = timedelta(days=3 * 365)
NOTIFICATION_RETENTION = timedelta(days=2 * 365)
# Messages du formulaire de contact : 3 ans après réception (durée usuelle pour une demande sans suite commerciale).
CONTACT_MESSAGE_RETENTION = timedelta(days=3 * 365)


def export_personal_data(user):
    """Everything WESKA INK holds about a customer account, as JSON-serialisable data."""
    profiles = list(Customer.objects.filter(user=user).order_by("pk"))
    orders = Order.objects.filter(customer__in=profiles).prefetch_related("items", "status_history").order_by("created_at")
    invoices = Invoice.objects.filter(order__customer__in=profiles, status=Invoice.Status.ISSUED).prefetch_related("credit_notes")
    return {
        "generated_at": timezone.now().isoformat(),
        "account": {
            "email": user.email,
            "first_name": user.first_name,
            "date_joined": user.date_joined.isoformat(),
            "last_login": user.last_login.isoformat() if user.last_login else None,
        },
        "profiles": [
            {
                "full_name": profile.full_name, "email": profile.email, "phone": profile.phone, "created_at": profile.created_at.isoformat(),
                "preferences": {
                    "preferred_fulfillment": profile.get_preferred_fulfillment_display() or None,
                    "marketing_opt_in": profile.marketing_opt_in,
                    "marketing_opt_in_at": profile.marketing_opt_in_at.isoformat() if profile.marketing_opt_in_at else None,
                },
                "addresses": [
                    {"label": address.label, "recipient_name": address.recipient_name, "phone": address.phone, "address": address.address,
                     "postal_code": address.postal_code, "city": address.city, "is_default": address.is_default}
                    for address in profile.addresses.all()
                ],
            }
            for profile in profiles
        ],
        "orders": [
            {
                "number": order.number,
                "created_at": order.created_at.isoformat(),
                "channel": order.get_channel_display(),
                "status": order.get_status_display(),
                "fulfillment": order.get_fulfillment_display(),
                "delivery_address": ", ".join(part for part in [order.shipping_address, order.shipping_postal_code, order.shipping_city] if part),
                "total_euros": f"{order.total_cents / 100:.2f}",
                "items": [{"name": item.product_name, "sku": item.sku, "quantity": item.quantity, "unit_price_euros": f"{item.unit_price_cents / 100:.2f}"} for item in order.items.all()],
                "history": [{"date": entry.created_at.isoformat(), "status": entry.get_new_status_display(), "note": entry.note} for entry in order.status_history.all()],
            }
            for order in orders
        ],
        "invoices": [
            {
                "number": invoice.number, "issue_date": invoice.issue_date.isoformat() if invoice.issue_date else None,
                "buyer_name": invoice.buyer_name, "buyer_address": invoice.buyer_address,
                "total_euros": f"{invoice.total_incl_tax_cents / 100:.2f}",
                "credit_notes": [note.number for note in invoice.credit_notes.all()],
            }
            for invoice in invoices
        ],
        "notifications": [
            {"date": notice.created_at.isoformat(), "title": notice.title, "message": notice.message}
            for notice in Notification.objects.filter(audience=Notification.Audience.CUSTOMER, recipient_user=user).order_by("created_at")
        ],
    }


def _anonymise_profile(customer):
    Order.objects.filter(customer=customer).update(shipping_address="", shipping_postal_code="", shipping_city="")
    Notification.objects.filter(Q(order__customer=customer, audience=Notification.Audience.CUSTOMER)).delete()
    customer.addresses.all().delete()
    customer.full_name = ERASED_NAME
    customer.email = ""
    customer.phone = ""
    customer.user = None
    customer.preferred_fulfillment = ""
    customer.marketing_opt_in = False
    customer.marketing_opt_in_at = None
    customer.save(update_fields=["full_name", "email", "phone", "user", "preferred_fulfillment", "marketing_opt_in", "marketing_opt_in_at"])


@transaction.atomic
def erase_customer_account(user):
    """Delete a customer account and anonymise its profiles. Refused while an order is open."""
    if user.is_staff or user.is_superuser:
        raise ValidationError("Un compte d'équipe ne peut pas être supprimé depuis l'espace client.")
    profiles = list(Customer.objects.select_for_update().filter(user=user))
    if Order.objects.filter(customer__in=profiles, status__in=OPEN_STATUSES).exists():
        raise ValidationError("Une commande est encore en cours. Tu pourras supprimer ton compte une fois qu'elle sera terminée ou annulée.")
    for profile in profiles:
        _anonymise_profile(profile)
    Notification.objects.filter(recipient_user=user).delete()
    user.delete()


@transaction.atomic
def erase_customer_profile(customer):
    """Staff-side erasure of a profile (request received by e-mail or in store)."""
    customer = Customer.objects.select_for_update().get(pk=customer.pk)
    if customer.orders.filter(status__in=OPEN_STATUSES).exists():
        raise ValidationError("Ce client a une commande en cours : termine-la ou annule-la avant d'effacer ses données.")
    user = customer.user
    _anonymise_profile(customer)
    if user and not (user.is_staff or user.is_superuser) and not Customer.objects.filter(user=user).exists():
        Notification.objects.filter(recipient_user=user).delete()
        user.delete()


def purge_expired_personal_data(now=None):
    """Retention job: anonymise inactive guest profiles and delete old notifications."""
    now = now or timezone.now()
    cutoff = now - INACTIVE_CUSTOMER_RETENTION
    inactive = (
        Customer.objects.filter(user__isnull=True, created_at__lt=cutoff)
        .exclude(full_name=ERASED_NAME)
        .annotate(last_order=Max("orders__created_at"))
        .filter(Q(last_order__isnull=True) | Q(last_order__lt=cutoff))
    )
    anonymised = 0
    for customer in inactive:
        if not customer.orders.filter(status__in=OPEN_STATUSES).exists():
            with transaction.atomic():
                _anonymise_profile(customer)
            anonymised += 1
    deleted, _ = Notification.objects.filter(created_at__lt=now - NOTIFICATION_RETENTION).delete()
    ContactMessage.objects.filter(created_at__lt=now - CONTACT_MESSAGE_RETENTION).delete()
    # Accounts never verified within 30 days are abandoned sign-ups.
    stale_signups = get_user_model().objects.filter(is_active=False, is_staff=False, is_superuser=False, last_login__isnull=True, date_joined__lt=now - timedelta(days=30))
    for user in stale_signups:
        if not Order.objects.filter(customer__user=user).exists():
            Customer.objects.filter(user=user).delete()
            user.delete()
    return anonymised, deleted
