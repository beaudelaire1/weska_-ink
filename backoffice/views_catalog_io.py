"""Catalogue as an Excel workbook: export, blank template, and a two-step import.

The import first checks the file and shows, row by row, what will be created or changed. Nothing
is saved until the person confirms; the checked rows wait in the session in between.
"""
from django.contrib import messages
from django.contrib.auth.decorators import user_passes_test
from django.core.exceptions import ValidationError
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from catalog.models import Product
from catalog.spreadsheet import ImportRow, WorkbookError, apply_rows, export_workbook, read_workbook, template_workbook
from core.permissions import staff_with

from .forms import ProductImportForm

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
SESSION_KEY = "catalog_import"


def _can_import(user):
    return staff_with("catalog.add_product")(user) and staff_with("catalog.change_product")(user)


def _xlsx(content, filename):
    response = HttpResponse(content, content_type=XLSX)
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


@user_passes_test(staff_with("catalog.view_product"))
def product_export(request):
    products = Product.objects.order_by("collection__display_order", "collection__name", "name")
    return _xlsx(export_workbook(products), f"weska-ink-catalogue-{timezone.localdate():%Y-%m-%d}.xlsx")


@user_passes_test(_can_import)
def product_import_template(request):
    return _xlsx(template_workbook(), "weska-ink-modele-import.xlsx")


@user_passes_test(_can_import)
def product_import(request):
    form = ProductImportForm(request.POST or None, request.FILES or None)
    rows = None
    if request.method == "POST" and form.is_valid():
        try:
            rows = read_workbook(form.cleaned_data["workbook"])
        except WorkbookError as error:
            form.add_error("workbook", str(error))
        else:
            request.session[SESSION_KEY] = {
                "filename": form.cleaned_data["workbook"].name,
                "rows": [row.to_session() for row in rows],
            }
    elif request.method == "GET":
        request.session.pop(SESSION_KEY, None)
    return render(request, "backoffice/product_import.html", {
        "form": form,
        "rows": rows,
        "filename": request.session.get(SESSION_KEY, {}).get("filename", "") if rows else "",
        **(_summary(rows) if rows else {}),
    })


def _summary(rows):
    valid = [row for row in rows if row.ok]
    return {
        "create_count": sum(row.action == "create" for row in valid),
        "update_count": sum(row.action == "update" and bool(row.changes) for row in valid),
        "unchanged_count": sum(row.action == "update" and not row.changes for row in valid),
        "error_count": len(rows) - len(valid),
        "new_collections": sorted({row.new_collection for row in valid if row.new_collection}, key=str.casefold),
        "draft_count": sum(row.values.get("status") == Product.Status.DRAFT for row in valid if row.action == "create"),
    }


@user_passes_test(_can_import)
@require_POST
def product_import_confirm(request):
    pending = request.session.get(SESSION_KEY)
    if not pending:
        messages.error(request, "L'aperçu a expiré. Choisis à nouveau ton fichier.")
        return redirect("backoffice:product_import")
    rows = [ImportRow.from_session(data) for data in pending["rows"]]
    try:
        created, updated = apply_rows(rows, request.user)
    except ValidationError as error:
        messages.error(request, f"Rien n'a été enregistré. {' '.join(error.messages)}")
        return redirect("backoffice:product_import")
    request.session.pop(SESSION_KEY, None)
    skipped = sum(not row.ok for row in rows)
    parts = [f"{created} produit{'s' if created > 1 else ''} créé{'s' if created > 1 else ''}", f"{updated} mis à jour"]
    if skipped:
        parts.append(f"{skipped} ligne{'s' if skipped > 1 else ''} ignorée{'s' if skipped > 1 else ''} car en erreur")
    messages.success(request, f"Import terminé : {', '.join(parts)}.")
    return redirect("backoffice:products")
