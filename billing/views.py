from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import user_passes_test
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from core.permissions import staff_with
from orders.models import Order

from .forms import CreditNoteForm, InvoiceDraftForm, InvoiceSettingsForm
from .models import CreditNote, Invoice, InvoiceSettings
from .pdf import render_credit_note_pdf, render_invoice_pdf
from .services import create_credit_note, create_invoice_from_order, issue_invoice


@user_passes_test(staff_with("billing.view_invoice"))
def invoice_list(request):
    invoices = Invoice.objects.select_related("order", "order__customer").prefetch_related("credit_notes")
    query = request.GET.get("q", "").strip()
    status = request.GET.get("status", "")
    if query:
        invoices = invoices.filter(Q(number__icontains=query) | Q(buyer_name__icontains=query) | Q(order__number__icontains=query))
    if status in dict(Invoice.Status.choices):
        invoices = invoices.filter(status=status)
    page_obj = Paginator(invoices, 25).get_page(request.GET.get("page"))
    available_orders = Order.objects.filter(
        status__in=Order.PAID_STATUSES,
    ).filter(invoice__isnull=True).select_related("customer")[:30]
    profile = InvoiceSettings.objects.order_by("pk").first()
    return render(request, "billing/invoice_list.html", {
        "invoices": page_obj.object_list,
        "page_obj": page_obj,
        "query": query,
        "selected_status": status,
        "statuses": Invoice.Status.choices,
        "available_orders": available_orders,
        "can_create": request.user.is_superuser or request.user.has_perm("billing.add_invoice"),
        "profile_ready": bool(profile and not profile.missing_for_issue()),
        "profile": profile,
        "missing": profile.missing_for_issue() if profile else ["Paramètres de facturation"],
        "can_change_settings": request.user.is_superuser or request.user.has_perm("billing.change_invoicesettings"),
        # Default export period: the previous calendar month, the usual handover to the accountant.
        "export_start": (timezone.localdate().replace(day=1) - timedelta(days=1)).replace(day=1),
        "export_end": timezone.localdate().replace(day=1) - timedelta(days=1),
    })


@user_passes_test(staff_with("billing.view_invoice"))
def invoice_export(request):
    """Issued invoices and credit notes for the accountant, one row per document and VAT rate.

    Amounts are the ones stored when each document was issued; nothing is recalculated here.
    """
    from backoffice.views_sales import _csv_response, _date_range, _local_day_start, euros

    start, end = _date_range(request)
    invoices = Invoice.objects.filter(status=Invoice.Status.ISSUED).select_related("order").order_by("issue_date", "number")
    notes = CreditNote.objects.select_related("invoice", "invoice__order").order_by("created_at", "number")
    if start:
        invoices = invoices.filter(issue_date__gte=start)
        notes = notes.filter(created_at__gte=_local_day_start(start))
    if end:
        invoices = invoices.filter(issue_date__lte=end)
        notes = notes.filter(created_at__lt=_local_day_start(end + timedelta(days=1)))
    rows = []
    for invoice in invoices:
        for tax in invoice.tax_breakdown or [{"rate": "", "base_cents": invoice.total_excl_tax_cents, "tax_cents": invoice.total_tax_cents, "gross_cents": invoice.total_incl_tax_cents}]:
            rows.append((invoice.issue_date, "Facture", invoice.number, "", invoice.buyer_name, invoice.order.number, tax, 1))
    for note in notes:
        breakdown = note.tax_breakdown or [{"rate": "", "base_cents": "", "tax_cents": "", "gross_cents": note.amount_cents}]
        for tax in breakdown:
            rows.append((timezone.localtime(note.created_at).date(), "Avoir", note.number, note.invoice.number, note.invoice.buyer_name, note.invoice.order.number, tax, -1))
    rows.sort(key=lambda row: (row[0], row[1] != "Facture", row[2]))

    label = f"{start:%Y-%m-%d}-au-{end:%Y-%m-%d}" if start and end else f"{timezone.localdate():%Y-%m-%d}"
    response, writer = _csv_response(f"factures-avoirs-weska-ink-{label}.csv")
    writer.writerow(["Date", "Type", "Numéro", "Facture d'origine", "Client", "Commande", "Taux de TVA (%)", "Montant HT (€)", "TVA (€)", "Montant TTC (€)"])

    def amount(value, sign):
        return "" if value in ("", None) else euros(sign * int(value))

    for day, kind, number, origin, buyer, order_number, tax, sign in rows:
        rate = str(tax.get("rate", "")).rstrip("0").rstrip(".").replace(".", ",")
        writer.writerow([
            day.strftime("%d/%m/%Y"), kind, number, origin, buyer, order_number, rate,
            amount(tax.get("base_cents"), sign), amount(tax.get("tax_cents"), sign), amount(tax.get("gross_cents"), sign),
        ])
    return response


@user_passes_test(staff_with("billing.add_invoice"))
def invoice_from_order(request, number):
    if request.method != "POST":
        return redirect("billing:list")
    order = get_object_or_404(Order, number=number)
    try:
        invoice = create_invoice_from_order(order_id=order.pk)
    except ValidationError as error:
        messages.error(request, error.messages[0] if error.messages else str(error))
        return redirect("billing:list")
    messages.success(request, f"Brouillon de facture prêt pour la commande {order.number}.")
    return redirect("billing:detail", pk=invoice.pk)


@user_passes_test(staff_with("billing.view_invoice"))
def invoice_detail(request, pk):
    invoice = get_object_or_404(Invoice.objects.select_related("order", "order__customer").prefetch_related("lines", "credit_notes"), pk=pk)
    profile = InvoiceSettings.objects.order_by("pk").first()
    form = InvoiceDraftForm(instance=invoice)
    line_errors = {}
    line_inputs = {}
    can_change = request.user.is_superuser or request.user.has_perm("billing.change_invoice")
    if request.method == "POST" and invoice.status == Invoice.Status.DRAFT:
        if not can_change:
            raise PermissionDenied
        form = InvoiceDraftForm(request.POST, instance=invoice)
        rates = {}
        issue_requested = request.POST.get("action") == "issue"
        tax_mode = profile.vat_mode if profile else InvoiceSettings.VatMode.UNSET
        if form.is_valid():
            for line in invoice.lines.all():
                if tax_mode == InvoiceSettings.VatMode.EXEMPT:
                    rates[line.pk] = Decimal("0.000")
                    continue
                raw_rate = request.POST.get(f"line_tax_{line.pk}", "").strip().replace(",", ".")
                line_inputs[line.pk] = raw_rate
                if not raw_rate and not issue_requested:
                    rates[line.pk] = None
                    continue
                try:
                    rate = Decimal(raw_rate)
                    if not rate.is_finite() or rate < 0 or rate > 100 or rate.as_tuple().exponent < -3:
                        raise InvalidOperation
                    rates[line.pk] = rate.quantize(Decimal("0.001"))
                except (InvalidOperation, ValueError):
                    line_errors[line.pk] = "Saisis un taux de TVA valide, entre 0 et 100 % (3 décimales max)."
            if not line_errors:
                with transaction.atomic():
                    invoice = form.save()
                    for line in invoice.lines.all():
                        line.tax_rate = rates[line.pk]
                        line.save(update_fields=["tax_rate"])
                if issue_requested:
                    try:
                        invoice = issue_invoice(invoice_id=invoice.pk)
                    except ValidationError as error:
                        form.add_error(None, error.messages[0] if error.messages else str(error))
                    else:
                        messages.success(request, f"La facture {invoice.number} a été émise et figée.")
                        return redirect("billing:detail", pk=invoice.pk)
                else:
                    messages.success(request, "Le brouillon de facture a été enregistré.")
                    return redirect("billing:detail", pk=invoice.pk)

    for line in invoice.lines.all():
        line.invoice_error = line_errors.get(line.pk)
        line.tax_rate_input = line_inputs.get(line.pk, line.tax_rate)
    return render(request, "billing/invoice_detail.html", {
        "invoice": invoice,
        "form": form,
        "line_errors": line_errors,
        "profile": profile,
        "can_change": can_change,
        "can_issue": can_change,
        "can_delete": request.user.is_superuser or request.user.has_perm("billing.delete_invoice"),
        "can_change_settings": request.user.is_superuser or request.user.has_perm("billing.change_invoicesettings"),
        "can_credit": request.user.is_superuser or request.user.has_perm("billing.add_creditnote"),
    })


@user_passes_test(staff_with("billing.delete_invoice"))
def invoice_delete_draft(request, pk):
    if request.method != "POST":
        return redirect("billing:list")
    invoice = get_object_or_404(Invoice, pk=pk, status=Invoice.Status.DRAFT)
    invoice.delete()
    messages.success(request, "Le brouillon a été supprimé. Aucune facture émise n'est supprimée.")
    return redirect("billing:list")


@user_passes_test(staff_with("billing.view_invoice"))
def invoice_pdf(request, pk):
    invoice = get_object_or_404(Invoice.objects.select_related("order", "order__customer").prefetch_related("lines"), pk=pk)
    if invoice.status != Invoice.Status.ISSUED:
        messages.error(request, "Le PDF est disponible après émission de la facture.")
        return redirect("billing:detail", pk=invoice.pk)
    response = HttpResponse(render_invoice_pdf(invoice), content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{invoice.number}.pdf"'
    return response


@user_passes_test(staff_with("billing.add_creditnote"))
def credit_note_create(request, pk):
    invoice = get_object_or_404(Invoice, pk=pk, status=Invoice.Status.ISSUED)
    form = CreditNoteForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        amount_cents = int((form.cleaned_data["amount_euros"] * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        try:
            note = create_credit_note(invoice_id=invoice.pk, amount_cents=amount_cents, reason=form.cleaned_data["reason"], actor=request.user)
        except ValidationError as error:
            form.add_error(None, error.messages[0] if error.messages else str(error))
        else:
            messages.success(request, f"L'avoir {note.number} a été créé. Son PDF est téléchargeable ci-dessous.")
            return redirect("billing:detail", pk=invoice.pk)
    return render(request, "billing/credit_note_form.html", {"invoice": invoice, "form": form})


@user_passes_test(staff_with("billing.view_creditnote"))
def credit_note_pdf(request, pk):
    note = get_object_or_404(CreditNote.objects.select_related("invoice", "invoice__order", "invoice__order__customer").prefetch_related("invoice__lines"), pk=pk)
    response = HttpResponse(render_credit_note_pdf(note), content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{note.number}.pdf"'
    return response


@user_passes_test(staff_with("billing.change_invoicesettings"))
def invoice_settings(request):
    profile, _ = InvoiceSettings.objects.get_or_create(pk=1)
    form = InvoiceSettingsForm(request.POST or None, instance=profile)
    if request.method == "POST" and form.is_valid():
        profile = form.save()
        if profile.missing_for_issue():
            messages.warning(request, "Paramètres enregistrés. Les factures resteront en brouillon tant que les champs requis ne sont pas complétés.")
        else:
            messages.success(request, "Paramètres enregistrés. Relis les mentions avant toute émission officielle.")
        return redirect("billing:settings")
    return render(request, "billing/invoice_settings.html", {"form": form, "profile": profile, "missing": profile.missing_for_issue()})
