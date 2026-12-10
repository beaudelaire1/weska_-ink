from django.contrib import admin

from .models import OutgoingEmail, ScheduledJobRun


@admin.register(ScheduledJobRun)
class ScheduledJobRunAdmin(admin.ModelAdmin):
    list_display = ("name", "last_success_at", "last_finished_at", "consecutive_failures", "run_count", "last_result")
    readonly_fields = [field.name for field in ScheduledJobRun._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(OutgoingEmail)
class OutgoingEmailAdmin(admin.ModelAdmin):
    """Account e-mails still queued, with the SMTP server's last answer.

    The body is never shown: it carries one-time links (verification, password reset).
    """

    list_display = ("subject", "recipients", "status", "attempts", "last_attempt_at", "created_at")
    list_filter = ("status",)
    fields = ("subject", "from_email", "to", "status", "attempts", "last_attempt_at", "last_error", "created_at")
    readonly_fields = fields

    @admin.display(description="destinataires")
    def recipients(self, obj):
        return ", ".join(obj.to)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
