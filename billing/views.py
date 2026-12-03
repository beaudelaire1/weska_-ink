from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import user_passes_test
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render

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
        status__in=[Order.Status.PAID, Order.Status.PROCESSING, Order.Status.READY, Order.Status.COMPLETED],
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
    })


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
