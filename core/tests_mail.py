from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from backoffice.models import Notification
from core.mail import send_pending_account_emails
from core.models import OutgoingEmail
from core.testing import make_staff
from orders.models import Customer


@override_settings(WESKA_EMAIL_DELIVERY="worker", TURNSTILE_SITE_KEY="", TURNSTILE_SECRET_KEY="")
class AccountEmailQueueTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("awa", email="awa@example.test", password="Tatouage-Ephemere-2026")
        Customer.objects.create(full_name="Awa Diallo", email="awa@example.test", user=self.user)

    def request_reset(self):
        return self.client.post(reverse("customer_portal:password_reset"), {"email": "awa@example.test"})

    def test_password_reset_answers_at_once_even_if_mail_is_down(self):
        with mock.patch("django.core.mail.backends.locmem.EmailBackend.send_messages", side_effect=OSError(101, "Network is unreachable")) as smtp:
            response = self.request_reset()
            smtp.assert_not_called()  # nothing is sent while the visitor waits
            self.assertEqual(response.status_code, 302)
            self.assertEqual(send_pending_account_emails(), (0, 1))
        queued = OutgoingEmail.objects.get()
        self.assertEqual((queued.status, queued.attempts), (OutgoingEmail.Status.FAILED, 1))

    def test_worker_sends_the_reset_link_then_forgets_it(self):
        self.request_reset()
        self.assertEqual(mail.outbox, [])
        self.assertEqual(send_pending_account_emails(), (1, 1))
        self.assertEqual(mail.outbox[0].to, ["awa@example.test"])
        self.assertIn("/mon-compte/", mail.outbox[0].body)
        self.assertEqual(mail.outbox[0].alternatives[0][1], "text/html")
        self.assertFalse(OutgoingEmail.objects.exists())  # the link is a secret: not kept once sent

    def test_retries_wait_and_end_with_a_team_alert(self):
        make_staff(None, superuser=True)
        self.request_reset()
        with mock.patch("django.core.mail.EmailMultiAlternatives.send", side_effect=OSError("down")):
            self.assertEqual(send_pending_account_emails(), (0, 1))
            self.assertEqual(send_pending_account_emails(), (0, 0))  # too early for the next try
            OutgoingEmail.objects.update(attempts=7, last_attempt_at=timezone.now() - timedelta(days=1))
            self.assertEqual(send_pending_account_emails(), (0, 1))
        self.assertEqual(send_pending_account_emails(), (0, 0))  # given up
        self.assertTrue(Notification.objects.filter(kind=Notification.Kind.OPERATIONS_ALERT).exists())
