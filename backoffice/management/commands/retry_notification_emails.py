from django.core.management.base import BaseCommand

from backoffice.notifications import retry_pending_notification_emails


class Command(BaseCommand):
    help = "Relance les e-mails de notification en attente ou en échec."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=100)

    def handle(self, *args, **options):
        limit = max(1, options["limit"])
        sent, checked = retry_pending_notification_emails(limit=limit)
        self.stdout.write(self.style.SUCCESS(f"{sent} e-mail(s) envoyé(s) sur {checked} notification(s) reprise(s)."))
