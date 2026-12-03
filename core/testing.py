"""Shared builders for the test suites. Kept out of production code paths."""
from decimal import Decimal
from itertools import count

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission

from billing.models import InvoiceSettings
from catalog.models import Product
from inventory.models import StockItem

TEST_STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}

_sequence = count(1)


def make_product(*, name=None, price="12.50", on_hand=10, reserved=0, threshold=3, status=Product.Status.PUBLISHED):
    index = next(_sequence)
    product = Product.objects.create(
        name=name or f"Flash test {index}",
        slug=f"flash-test-{index}",
        sku=f"WI-T-{index:04d}",
        price=Decimal(price),
        cost=Decimal("2.00"),
        status=status,
    )
    StockItem.objects.filter(product=product).update(
        quantity_on_hand=on_hand, quantity_reserved=reserved, alert_threshold=threshold,
    )
    product.refresh_from_db()
    return product


def make_staff(username=None, *permissions, superuser=False, email=""):
    """Create an active staff account holding ``app_label.codename`` permissions."""
    User = get_user_model()
    user = User.objects.create_user(
        username or f"staff-{next(_sequence)}", email=email, password="test-password-123",
        is_staff=True, is_superuser=superuser,
    )
    for permission in permissions:
        app_label, codename = permission.split(".")
        user.user_permissions.add(Permission.objects.get(content_type__app_label=app_label, codename=codename))
    return user


def make_invoice_settings(vat_mode=InvoiceSettings.VatMode.TAXABLE):
    """Complete seller profile. The VAT regime here is a fixture value, not a fiscal decision."""
    return InvoiceSettings.objects.create(
        legal_name="WESKA INK TEST", legal_form="EI", company_identifier="000 000 000",
        address_line="1 rue du Test", postal_code="97300", city="Cayenne", country="Guyane française",
        email="facturation@example.test", payment_terms="Paiement comptant", early_discount_terms="Pas d'escompte",
        vat_mode=vat_mode, vat_number="FR00000000000" if vat_mode == InvoiceSettings.VatMode.TAXABLE else "",
        vat_exemption_mention="TVA non applicable (test)" if vat_mode == InvoiceSettings.VatMode.EXEMPT else "",
    )
