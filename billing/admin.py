from django.contrib import admin

from .models import CreditNote, Invoice, InvoiceLine, InvoiceSequence, InvoiceSettings


class InvoiceLineInline(admin.TabularInline):
    model = InvoiceLine
    extra = 0
    can_delete = False
    readonly_fields = tuple(field.name for field in InvoiceLine._meta.fields if field.name != "id")

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(Invoice)
class InvoiceAdmin(admin.ModelAdmin):
    list_display = ("number", "order", "buyer_name", "status", "issue_date", "total_incl_tax_cents")
    list_filter = ("status", "issue_date")
    search_fields = ("number", "order__number", "buyer_name", "buyer_identifier")
    readonly_fields = tuple(field.name for field in Invoice._meta.fields if field.name != "id")
    inlines = (InvoiceLineInline,)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return bool(obj and obj.status == Invoice.Status.DRAFT)


@admin.register(InvoiceSettings)
class InvoiceSettingsAdmin(admin.ModelAdmin):
    list_display = ("legal_name", "company_identifier", "vat_mode", "updated_at")

    def has_add_permission(self, request):
        return not InvoiceSettings.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(CreditNote)
class CreditNoteAdmin(admin.ModelAdmin):
    list_display = ("number", "invoice", "amount_cents", "reason", "created_at")
    readonly_fields = tuple(field.name for field in CreditNote._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(InvoiceSequence)
class InvoiceSequenceAdmin(admin.ModelAdmin):
    list_display = ("kind", "year", "next_number")
    readonly_fields = tuple(field.name for field in InvoiceSequence._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
