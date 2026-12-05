from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from orders.models import Order

from .models import CreditNote, Invoice, InvoiceLine, InvoiceSequence, InvoiceSettings


def _allocate_number(kind, document_date=None):
    year = (document_date or timezone.localdate()).year
    sequence, _ = InvoiceSequence.objects.get_or_create(kind=kind, year=year)
    sequence = InvoiceSequence.objects.select_for_update().get(pk=sequence.pk)
    allocated = sequence.next_number
    sequence.next_number += 1
    sequence.save(update_fields=["next_number"])
    code = "F" if kind == InvoiceSequence.Kind.INVOICE else "A"
    return f"WI-{code}-{year}-{allocated:05d}"


@transaction.atomic
def create_invoice_from_order(*, order_id):
    order = Order.objects.select_for_update().get(pk=order_id)
    if order.status not in {Order.Status.PAID, Order.Status.PROCESSING, Order.Status.READY, Order.Status.COMPLETED}:
        raise ValidationError("Une facture ne peut être créée qu'à partir d'une commande payée.")
    if not order.items.exists():
        raise ValidationError("Cette commande ne contient aucune ligne à facturer.")
    invoice, created = Invoice.objects.get_or_create(
        order=order,
        defaults={
            "buyer_name": order.customer.full_name if order.customer_id else "",
            "buyer_address": ", ".join(part for part in [order.shipping_address, order.shipping_postal_code, order.shipping_city] if part),
            "shipping_cents": order.shipping_cents,
            "discount_cents": order.discount_cents,
        },
    )
    if created:
        for position, item in enumerate(order.items.order_by("pk"), start=1):
            InvoiceLine.objects.create(
                invoice=invoice,
                position=position,
                description=item.product_name,
                sku=item.sku,
                quantity=item.quantity,
                unit_price_ttc_cents=item.unit_price_cents,
            )
    return invoice


def _decimal_rate(value):
    try:
        rate = Decimal(value)
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValidationError("Le taux de TVA doit être un nombre valide.") from exc
    if not rate.is_finite() or rate < 0 or rate > 100:
        raise ValidationError("Chaque taux de TVA doit être compris entre 0 et 100 %.")
    return rate.quantize(Decimal("0.001"))


def _ht_from_ttc(gross_cents, rate):
    multiplier = Decimal("100") / (Decimal("100") + rate)
    return int((Decimal(gross_cents) * multiplier).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


@transaction.atomic
def issue_invoice(*, invoice_id):
    invoice = Invoice.objects.select_for_update().select_related("order").get(pk=invoice_id)
    if invoice.status != Invoice.Status.DRAFT:
        raise ValidationError("Seul un brouillon peut être émis.")
    order = invoice.order
    if order.status not in {Order.Status.PAID, Order.Status.PROCESSING, Order.Status.READY, Order.Status.COMPLETED}:
        raise ValidationError("La commande associée n'est pas payée.")
    settings = InvoiceSettings.objects.order_by("pk").first()
    if settings is None:
        raise ValidationError("Renseigne d'abord les paramètres de facturation.")
    missing = settings.missing_for_issue()
    if missing:
        raise ValidationError("Paramètres de facturation incomplets : " + ", ".join(missing) + ".")
    if invoice.discount_cents and settings.vat_mode != InvoiceSettings.VatMode.EXEMPT:
        # With VAT, splitting a basket-wide discount across rates is a tax decision that has not been made.
        raise ValidationError("Cette commande contient une remise. Avec TVA, sa répartition entre les taux doit être validée avant de pouvoir émettre la facture.")
    if not invoice.buyer_name.strip() or not invoice.buyer_address.strip():
        raise ValidationError("Le nom et l'adresse de facturation du client sont requis.")
    if invoice.buyer_type == Invoice.BuyerType.PROFESSIONAL and not invoice.buyer_identifier.strip():
        raise ValidationError("Renseigne l'identifiant légal du client professionnel.")

    lines = list(invoice.lines.select_for_update().order_by("position"))
    if not lines:
        raise ValidationError("Une facture sans ligne ne peut pas être émise.")
    gross_total = 0
    total_ht = 0
    total_tax = 0
    breakdown = {}
    shipping_ht = 0

    for line in lines:
        if settings.vat_mode == InvoiceSettings.VatMode.EXEMPT:
            rate = Decimal("0.000")
        else:
            if line.tax_rate is None:
                raise ValidationError(f"Renseigne le taux de TVA de « {line.description} » avant l'émission.")
            rate = _decimal_rate(line.tax_rate)
        line_gross = line.line_total_ttc_cents
        line.unit_price_ht_cents = _ht_from_ttc(line.unit_price_ttc_cents, rate)
        line_ht = line.unit_price_ht_cents * line.quantity
        line.line_total_ht_cents = line_ht
        line.tax_rate = rate
        line.save(update_fields=["unit_price_ht_cents", "line_total_ht_cents", "tax_rate"])
        line_tax = line_gross - line_ht
        gross_total += line_gross
        total_ht += line_ht
        total_tax += line_tax
        key = str(rate)
        bucket = breakdown.setdefault(key, {"rate": key, "base_cents": 0, "tax_cents": 0, "gross_cents": 0})
        bucket["base_cents"] += line_ht
        bucket["tax_cents"] += line_tax
        bucket["gross_cents"] += line_gross

    if invoice.shipping_cents:
        if settings.vat_mode == InvoiceSettings.VatMode.EXEMPT:
            shipping_rate = Decimal("0.000")
        elif invoice.shipping_tax_rate is None:
            raise ValidationError("Renseigne le taux de TVA applicable aux frais de livraison.")
        else:
            shipping_rate = _decimal_rate(invoice.shipping_tax_rate)
        invoice.shipping_tax_rate = shipping_rate
        shipping_ht = _ht_from_ttc(invoice.shipping_cents, shipping_rate)
        shipping_tax = invoice.shipping_cents - shipping_ht
        total_ht += shipping_ht
        total_tax += shipping_tax
        gross_total += invoice.shipping_cents
        key = str(shipping_rate)
        bucket = breakdown.setdefault(key, {"rate": key, "base_cents": 0, "tax_cents": 0, "gross_cents": 0})
        bucket["base_cents"] += shipping_ht
        bucket["tax_cents"] += shipping_tax
        bucket["gross_cents"] += invoice.shipping_cents

    if invoice.discount_cents:
        # Without VAT the discount simply lowers the 0 % base: HT and TTC are the same amount.
        key = str(Decimal("0.000"))
        bucket = breakdown.setdefault(key, {"rate": key, "base_cents": 0, "tax_cents": 0, "gross_cents": 0})
        bucket["base_cents"] -= invoice.discount_cents
        bucket["gross_cents"] -= invoice.discount_cents
        total_ht -= invoice.discount_cents
        gross_total -= invoice.discount_cents

    if gross_total != order.total_cents:
        raise ValidationError("Le total de la facture ne correspond pas au total enregistré sur la commande.")

    today = timezone.localdate()
    invoice.number = _allocate_number(InvoiceSequence.Kind.INVOICE, today)
    invoice.status = Invoice.Status.ISSUED
    invoice.issue_date = today
    invoice.transaction_date = timezone.localtime(order.created_at).date()
    invoice.total_excl_tax_cents = total_ht
    invoice.total_tax_cents = total_tax
    invoice.total_incl_tax_cents = gross_total
    invoice.shipping_excl_tax_cents = shipping_ht
    invoice.tax_breakdown = sorted(breakdown.values(), key=lambda row: Decimal(row["rate"]))
    invoice.seller_snapshot = {
        "legal_name": settings.legal_name,
        "trade_name": settings.trade_name,
        "legal_form": settings.legal_form,
        "company_identifier": settings.company_identifier,
        "registry_city": settings.registry_city,
        "share_capital": settings.share_capital,
        "address": ", ".join(part for part in [settings.address_line, settings.postal_code, settings.city, settings.country] if part),
        "email": settings.email,
        "phone": settings.phone,
    }
    invoice.vat_mode_snapshot = settings.vat_mode
    invoice.vat_number_snapshot = settings.vat_number
    invoice.vat_exemption_mention_snapshot = settings.vat_exemption_mention
    invoice.payment_terms_snapshot = settings.payment_terms
    invoice.early_discount_terms_snapshot = settings.early_discount_terms
    invoice.late_penalty_rate_snapshot = settings.late_penalty_rate if settings.sells_to_professionals else None
    invoice.recovery_indemnity_euros_snapshot = settings.recovery_indemnity_euros if settings.sells_to_professionals else None
    invoice.issued_at = timezone.now()
    invoice.save()
    from backoffice.notifications import notify_invoice_issued
    notify_invoice_issued(invoice)
    return invoice


@transaction.atomic
def create_credit_note(*, invoice_id, amount_cents, reason, actor=None):
    invoice = Invoice.objects.select_for_update().get(pk=invoice_id)
    if invoice.status != Invoice.Status.ISSUED:
        raise ValidationError("Un avoir ne peut être créé que pour une facture émise.")
    try:
        amount_cents = int(amount_cents)
    except (TypeError, ValueError) as exc:
        raise ValidationError("Saisis un montant valide.") from exc
    reason = (reason or "").strip()
    if amount_cents <= 0 or not reason:
        raise ValidationError("Saisis un montant positif et le motif de l'avoir.")
    existing = sum(note.amount_cents for note in invoice.credit_notes.select_for_update())
    if amount_cents > invoice.total_incl_tax_cents - existing:
        raise ValidationError("Le montant de l'avoir dépasse le solde encore créditable.")

    sequence_number = _allocate_number(InvoiceSequence.Kind.CREDIT_NOTE, timezone.localdate())
    original = invoice.tax_breakdown
    available_gross = {row["rate"]: int(row["gross_cents"]) for row in original}
    for note in invoice.credit_notes.all():
        for row in note.tax_breakdown:
            available_gross[row["rate"]] = max(0, available_gross.get(row["rate"], 0) - int(row["gross_cents"]))
    total_available = sum(available_gross.values())
    if total_available < amount_cents:
        raise ValidationError("Le solde fiscal de cette facture ne permet pas cet avoir.")

    shares = {}
    remainders = []
    allocated = 0
    for rate, gross in available_gross.items():
        exact = Decimal(amount_cents) * Decimal(gross) / Decimal(total_available) if total_available else Decimal(0)
        share = int(exact)
        shares[rate] = share
        allocated += share
        remainders.append((exact - share, rate))
    for _, rate in sorted(remainders, reverse=True)[:amount_cents - allocated]:
        shares[rate] += 1

    credit_breakdown = []
    for rate, gross in shares.items():
        if gross <= 0:
            continue
        ht = _ht_from_ttc(gross, Decimal(rate))
        credit_breakdown.append({"rate": rate, "gross_cents": gross, "base_cents": ht, "tax_cents": gross - ht})
    note = CreditNote.objects.create(
        invoice=invoice,
        number=sequence_number,
        amount_cents=amount_cents,
        tax_breakdown=credit_breakdown,
        reason=reason,
        created_by=actor,
    )
    from backoffice.notifications import notify_credit_note_issued
    notify_credit_note_issued(note)
    return note
