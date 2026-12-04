import io
import json
from unittest import mock
from urllib import error

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse

from core import turnstile
from orders.models import Customer

User = get_user_model()
KEYS = {"TURNSTILE_SITE_KEY": "site-key-test", "TURNSTILE_SECRET_KEY": "secret-key-test"}


def siteverify(payload):
    response = mock.MagicMock()
    response.__enter__.return_value = io.BytesIO(json.dumps(payload).encode())
    return response


class VerifyTests(TestCase):
    @override_settings(**KEYS)
    def test_accepts_token_issued_for_the_action(self):
        with mock.patch("core.turnstile.request.urlopen", return_value=siteverify({"success": True, "action": "login"})) as urlopen:
            self.assertTrue(turnstile.verify("jeton", "login", "203.0.113.5"))
        sent = urlopen.call_args.args[0]
        self.assertEqual(sent.full_url, turnstile.SITEVERIFY_URL)
        body = sent.data.decode()
        self.assertIn("secret=secret-key-test", body)
        self.assertIn("response=jeton", body)
        self.assertIn("remoteip=203.0.113.5", body)

    @override_settings(**KEYS)
    def test_refuses_token_from_another_form(self):
        with mock.patch("core.turnstile.request.urlopen", return_value=siteverify({"success": True, "action": "contact"})):
            self.assertFalse(turnstile.verify("jeton", "login"))

    @override_settings(**KEYS)
    def test_refuses_rejected_token(self):
        with mock.patch("core.turnstile.request.urlopen", return_value=siteverify({"success": False, "error-codes": ["timeout-or-duplicate"]})):
            self.assertFalse(turnstile.verify("jeton", "login"))

    @override_settings(**KEYS)
    def test_unreachable_cloudflare_fails_closed(self):
        with mock.patch("core.turnstile.request.urlopen", side_effect=error.URLError("down")):
            with self.assertRaises(turnstile.TurnstileUnavailable):
                turnstile.verify("jeton", "login")


class DisabledTests(TestCase):
    @override_settings(TURNSTILE_SITE_KEY="", TURNSTILE_SECRET_KEY="")
    def test_forms_unchanged_without_keys(self):
        response = self.client.get(reverse("customer_portal:login"))
        self.assertNotContains(response, "data-turnstile")
        self.assertNotIn("turnstile", response.context["form"].fields)


@override_settings(**KEYS)
class ProtectedFormsTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("client", email="client@example.test", password="client-password-123")
        Customer.objects.create(user=self.user, full_name="Camille", email="client@example.test")

    def verify_ok(self, action):
        return mock.patch("core.turnstile.verify", side_effect=lambda token, expected, ip=None: token == "bon" and expected == action)

    def test_public_forms_render_the_widget_with_their_action(self):
        for url, action in [
            (reverse("customer_portal:login"), "login"),
            (reverse("customer_portal:signup"), "signup"),
            (reverse("customer_portal:resend_verification"), "resend_verification"),
            (reverse("customer_portal:password_reset"), "password_reset"),
            (reverse("contact"), "contact"),
            (reverse("backoffice:login"), "staff_login"),
        ]:
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertContains(response, 'data-sitekey="site-key-test"')
                self.assertContains(response, f'data-action="{action}"')
                self.assertContains(response, 'data-appearance="always"')
                self.assertContains(response, "js/turnstile")

    def test_login_without_token_never_reaches_authentication(self):
        with mock.patch("customer_portal.views.authenticate") as authenticate:
            response = self.client.post(reverse("customer_portal:login"), {"email": "client@example.test", "password": "client-password-123"})
        authenticate.assert_not_called()
        self.assertContains(response, turnstile.MESSAGE_MISSING)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_login_with_valid_token(self):
        with self.verify_ok("login"):
            response = self.client.post(reverse("customer_portal:login"), {"email": "client@example.test", "password": "client-password-123", "turnstile": "bon"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(int(self.client.session["_auth_user_id"]), self.user.pk)

    def test_rejected_token_hides_other_field_errors(self):
        with self.verify_ok("signup"):
            response = self.client.post(reverse("customer_portal:signup"), {
                "full_name": "Robot", "email": "client@example.test",
                "password1": "x", "password2": "y", "turnstile": "mauvais",
            })
        self.assertContains(response, turnstile.MESSAGE_FAILED)
        self.assertNotContains(response, "Un compte utilise déjà cette adresse")
        self.assertEqual(User.objects.count(), 1)

    def test_cloudflare_down_refuses_with_clear_message(self):
        with mock.patch("core.turnstile.verify", side_effect=turnstile.TurnstileUnavailable):
            response = self.client.post(reverse("contact"), {
                "full_name": "Camille", "email": "c@example.test", "subject": "Question",
                "message": "Bonjour", "turnstile": "bon",
            })
        self.assertContains(response, turnstile.MESSAGE_UNAVAILABLE)
        self.assertEqual(len(mail.outbox), 0)

    def test_contact_with_valid_token_is_sent(self):
        with self.verify_ok("contact"):
            response = self.client.post(reverse("contact"), {
                "full_name": "Camille", "email": "c@example.test", "subject": "Question",
                "message": "Bonjour", "turnstile": "bon",
            })
        self.assertEqual(response.status_code, 302)

    def test_token_is_verified_once_per_submission(self):
        with mock.patch("core.turnstile.verify", return_value=True) as verify:
            self.client.post(reverse("customer_portal:password_reset"), {"email": "client@example.test", "turnstile": "bon"})
        verify.assert_called_once()

    def test_staff_login_requires_token(self):
        User.objects.create_user("equipe", email="equipe@example.test", password="staff-password-123", is_staff=True)
        response = self.client.post(reverse("backoffice:login"), {"username": "equipe", "password": "staff-password-123"})
        self.assertContains(response, turnstile.MESSAGE_MISSING)
        self.assertNotIn("_auth_user_id", self.client.session)
