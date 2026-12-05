"""Queued delivery of account e-mails.

``account_mail_connection()`` returns a Django e-mail backend that records each message in
``OutgoingEmail`` instead of talking to SMTP. In production (``WESKA_EMAIL_DELIVERY=worker``)
the background worker sends them; in ``immediate`` mode (local development) they are sent
right after the surrounding transaction commits. Either way a failure is retried.
"""
import logging
from datetime import timedelta

from django.conf import settings
from django.core.mail import EmailMultiAlternatives, get_connection
from django.core.mail.backends.base import BaseEmailBackend
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .models import OutgoingEmail

logger = logging.getLogger(__name__)
FAILED_RETENTION_DAYS = 7


class QueuedEmailBackend(BaseEmailBackend):
    def send_messages(self, email_messages):
        for message in email_messages:
            queue_email(message)
        return len(email_messages)


def account_mail_connection():
    return QueuedEmailBackend(fail_silently=False)


def queue_email(message):
    html = next((content for content, mimetype in getattr(message, "alternatives", []) if mimetype == "text/html"), "")
    outgoing = OutgoingEmail.objects.create(
        subject=str(message.subject)[:255],
        from_email=message.from_email or settings.DEFAULT_FROM_EMAIL,
        to=list(message.to),
        reply_to=list(message.reply_to or []),
        body=message.body,
        html_body=html,
    )
    if settings.WESKA_EMAIL_DELIVERY == "immediate":
        transaction.on_commit(lambda: deliver_outgoing_email(outgoing.pk))
    return outgoing


def deliver_outgoing_email(pk):
    # Imported here: the retry policy is shared with team notifications.
    from backoffice.notifications import MAX_EMAIL_ATTEMPTS, SENDING_TIMEOUT, notify_operations_alert

    now = timezone.now()
    with transaction.atomic():
        outgoing = OutgoingEmail.objects.select_for_update().filter(pk=pk).first()
        if not outgoing or outgoing.attempts >= MAX_EMAIL_ATTEMPTS:
            return False
        if outgoing.status == OutgoingEmail.Status.SENDING and outgoing.last_attempt_at and outgoing.last_attempt_at > now - SENDING_TIMEOUT:
            return False
        outgoing.status = OutgoingEmail.Status.SENDING
        outgoing.attempts += 1
        outgoing.last_attempt_at = now
        outgoing.save(update_fields=["status", "attempts", "last_attempt_at"])

    message = EmailMultiAlternatives(
        subject=outgoing.subject,
        body=outgoing.body,
        from_email=outgoing.from_email,
        to=outgoing.to,
        reply_to=outgoing.reply_to or None,
        connection=get_connection(fail_silently=False),
    )
    message.encoding = "utf-8"
    if outgoing.html_body:
        message.attach_alternative(outgoing.html_body, "text/html")
    try:
        if message.send() != 1:
            raise RuntimeError("Le serveur e-mail n'a confirmé aucun envoi.")
    except Exception as error:  # the next run retries; the page that queued it is long gone
        logger.exception("Account e-mail %s could not be sent", outgoing.pk)
        OutgoingEmail.objects.filter(pk=outgoing.pk).update(status=OutgoingEmail.Status.FAILED, last_error=str(error)[:4000])
        if outgoing.attempts >= MAX_EMAIL_ATTEMPTS:
            notify_operations_alert(
                event_key=f"account-email-exhausted:{outgoing.pk}",
                title="E-mail client non distribué",
                message=(
                    f"L'e-mail « {outgoing.subject} » destiné à {', '.join(outgoing.to)} a échoué "
                    f"{MAX_EMAIL_ATTEMPTS} fois et ne sera plus relancé. Dernière erreur : {str(error)[:300]}"
                ),
                email_staff=False,
            )
        return False
    OutgoingEmail.objects.filter(pk=outgoing.pk).delete()
    return True


def send_pending_account_emails(limit=200):
    from backoffice.notifications import EMAIL_RETRY_DELAYS, MAX_EMAIL_ATTEMPTS, SENDING_TIMEOUT

    now = timezone.now()
    OutgoingEmail.objects.filter(attempts__gte=MAX_EMAIL_ATTEMPTS, created_at__lt=now - timedelta(days=FAILED_RETENTION_DAYS)).delete()
    stale_sending = Q(status=OutgoingEmail.Status.SENDING, last_attempt_at__lte=now - SENDING_TIMEOUT)
    pending = OutgoingEmail.objects.filter(attempts__lt=MAX_EMAIL_ATTEMPTS).filter(
        Q(status__in=[OutgoingEmail.Status.PENDING, OutgoingEmail.Status.FAILED]) | stale_sending
    )
    ids = [
        pk for pk, attempts, last_attempt in pending.values_list("pk", "attempts", "last_attempt_at")
        if last_attempt is None or last_attempt <= now - EMAIL_RETRY_DELAYS[min(attempts, len(EMAIL_RETRY_DELAYS) - 1)]
    ][:limit]
    sent = sum(1 for pk in ids if deliver_outgoing_email(pk))
    return sent, len(ids)
