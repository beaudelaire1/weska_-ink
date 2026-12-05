from datetime import timedelta
from unittest import mock

from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from backoffice.models import Notification
from backoffice.notifications import retry_pending_notification_emails
from core.models import ContactMessage
from core.testing import make_staff

CONTACT = {"full_name": "Awa Diallo", "email": "awa@example.test", "phone": "0694 00 00 00", "subject": "motif", "message": "Bonjour,\nle motif Vague existe-t-il en plus grand ?"}


@override_settings(WESKA_EMAIL_DELIVERY="worker", WESKA_ADMIN_EMAILS=["contact@weska-ink.fr"], TURNSTILE_SITE_KEY="", TURNSTILE_SECRET_KEY="")
class ContactMessageTests(TestCase):
    def test_message_is_kept_and_answered_instantly_even_if_mail_is_down(self):
        with mock.patch("django.core.mail.EmailMultiAlternatives.send", side_effect=OSError(101, "Network is unreachable")):
            response = self.client.post(reverse("contact"), CONTACT)
            self.assertRedirects(response, reverse("contact"))
            retry_pending_notification_emails()
        contact = ContactMessage.objects.get()
        self.assertEqual((contact.subject_label, contact.status), ("Question sur un motif", ContactMessage.Status.NEW))
        notification = Notification.objects.get(kind=Notification.Kind.CONTACT_MESSAGE)
        self.assertEqual(notification.email_status, Notification.EmailStatus.FAILED)
        self.assertEqual(notification.target_path, reverse("backoffice:contact_message", args=[contact.pk]))

    def test_confirmation_replaces_the_form_once(self):
        response = self.client.post(reverse("contact"), CONTACT, follow=True)
        self.assertContains(response, "Merci Awa, on s'en occupe.")
        self.assertContains(response, "awa@example.test")
        self.assertNotContains(response, 'name="message"')
        self.assertContains(self.client.get(reverse("contact")), 'name="message"')

    def test_team_email_replies_to_the_visitor_once_mail_works(self):
        self.client.post(reverse("contact"), CONTACT)
        retry_pending_notification_emails()
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["contact@weska-ink.fr"])
        self.assertEqual(mail.outbox[0].reply_to, ["awa@example.test"])
        self.assertIn("Awa Diallo", mail.outbox[0].subject)

    def test_personal_staff_addresses_get_no_email_when_team_mailbox_is_set(self):
        admin = make_staff(None, superuser=True, email="perso@example.test")
        self.client.post(reverse("contact"), CONTACT)
        retry_pending_notification_emails()
        self.assertTrue(Notification.objects.filter(recipient_user=admin, recipient_email="").exists())
        self.assertEqual([message.to for message in mail.outbox], [["contact@weska-ink.fr"]])

    def test_alerts_queued_for_personal_addresses_are_never_emailed(self):
        admin = make_staff(None, superuser=True, email="perso@example.test")
        queued = Notification.objects.create(
            audience=Notification.Audience.STAFF, kind=Notification.Kind.CONTACT_MESSAGE, dedupe_key="ancien", title="Ancien",
            message="", target_path="/", recipient_user=admin, recipient_email="perso@example.test",
            email_status=Notification.EmailStatus.FAILED, email_error="Network is unreachable", email_attempts=1,
        )
        retry_pending_notification_emails()
        queued.refresh_from_db()
        self.assertEqual((queued.recipient_email, queued.email_error), ("", ""))
        self.assertEqual(mail.outbox, [])

    @override_settings(WESKA_ADMIN_EMAILS=[])
    def test_staff_accounts_are_the_fallback_without_team_mailbox(self):
        make_staff(None, superuser=True, email="perso@example.test")
        self.client.post(reverse("contact"), CONTACT)
        retry_pending_notification_emails()
        self.assertEqual([message.to for message in mail.outbox], [["perso@example.test"]])

    def test_failed_emails_are_retried_with_growing_delays(self):
        self.client.post(reverse("contact"), CONTACT)
        notification = Notification.objects.get()
        with mock.patch("django.core.mail.EmailMultiAlternatives.send", side_effect=OSError("down")):
            self.assertEqual(retry_pending_notification_emails(), (0, 1))
            self.assertEqual(retry_pending_notification_emails(), (0, 0))  # trop tôt pour réessayer
        Notification.objects.filter(pk=notification.pk).update(email_last_attempt_at=timezone.now() - timedelta(minutes=3))
        self.assertEqual(retry_pending_notification_emails(), (1, 1))
        self.assertEqual(len(mail.outbox), 1)


class ContactInboxTests(TestCase):
    def setUp(self):
        self.contact = ContactMessage.objects.create(full_name="Awa Diallo", email="awa@example.test", subject="motif", subject_label="Question sur un motif", message="Bonjour")

    def test_inbox_lists_opens_and_handles_messages(self):
        staff = make_staff(None, "core.view_contactmessage", "core.change_contactmessage")
        self.client.force_login(staff)
        page = self.client.get(reverse("backoffice:contact_messages"))
        self.assertContains(page, "Awa Diallo")
        detail = self.client.get(reverse("backoffice:contact_message", args=[self.contact.pk]))
        self.assertContains(detail, "mailto:awa@example.test?subject=")
        self.client.post(reverse("backoffice:contact_message_update", args=[self.contact.pk]), {"action": "handled"})
        self.contact.refresh_from_db()
        self.assertEqual((self.contact.status, self.contact.handled_by), (ContactMessage.Status.HANDLED, staff))
        self.assertNotContains(self.client.get(reverse("backoffice:contact_messages")), "Awa Diallo")
        self.assertContains(self.client.get(reverse("backoffice:contact_messages") + "?vue=traites"), "Awa Diallo")

    def test_inbox_needs_permission(self):
        self.client.force_login(make_staff(None, "orders.view_order"))
        self.assertNotEqual(self.client.get(reverse("backoffice:contact_messages")).status_code, 200)
        self.client.force_login(make_staff(None, "core.view_contactmessage"))
        response = self.client.post(reverse("backoffice:contact_message_update", args=[self.contact.pk]), {"action": "handled"})
        self.assertIn(response.status_code, (302, 403))
        self.contact.refresh_from_db()
        self.assertEqual(self.contact.status, ContactMessage.Status.NEW)
