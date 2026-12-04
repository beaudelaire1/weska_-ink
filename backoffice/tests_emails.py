"""HTML e-mails: shared layout, per-kind headlines, order steps, security notices."""
import io

from django.contrib.auth import get_user_model
from django.core import mail
from django.template.loader import render_to_string
from django.test import TestCase, override_settings
from django.urls import reverse

from backoffice.models import Notification
from backoffice.notifications import _email_context
from core.testing import TEST_STORAGES, make_product, make_staff
from orders.models import Customer, Order
from orders.services import create_pos_order

User = get_user_model()
SITE = "https://boutique.example"


@override_settings(STORAGES=TEST_STORAGES, WESKA_SITE_URL=SITE)
class EmailTemplateTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("client-mail", email="awa@example.test", password="Tatouage-Ephemere-2026", first_name="Awa")
        self.customer = Customer.objects.create(user=self.user, full_name="Awa", email="awa@example.test")
        self.staff = make_staff()
        self.order = create_pos_order([{"product": make_product(name="Rose sauvage", on_hand=5), "quantity": 2}], "CASH", self.staff, self.customer)
        Order.objects.filter(pk=self.order.pk).update(status=Order.Status.PAID, channel=Order.Channel.WEB)
        self.order.refresh_from_db()

    def notification(self, kind, audience=Notification.Audience.CUSTOMER, title=None):
        return Notification(
            kind=kind, audience=audience, order=self.order, title=title or f"Paiement confirmé · {self.order.number}",
            message="Merci !", target_path=f"/mon-compte/commandes/{self.order.number}/", recipient_user=self.user,
        )

    def test_customer_order_email_has_headline_steps_and_branded_shell(self):
        context = _email_context(self.notification(Notification.Kind.PAYMENT_CONFIRMED))
        self.assertEqual(context["headline"], "Merci, ta commande est confirmée.")
        self.assertEqual([step["state"] for step in context["steps"]], ["current", "upcoming", "upcoming", "upcoming"])
        html = render_to_string("emails/notification.html", context)
        for expected in ("Merci, ta commande est confirmée.", "Prête à retirer", "Suivre ma commande", "Rose sauvage", f"{SITE}/contact/", "L'équipe WESKA INK"):
            self.assertIn(expected, html)
        text = render_to_string("emails/notification.txt", context)
        self.assertIn("[>] Confirmée", text)

    def test_ready_headline_depends_on_fulfillment(self):
        Order.objects.filter(pk=self.order.pk).update(status=Order.Status.READY)
        self.order.refresh_from_db()
        self.assertEqual(_email_context(self.notification(Notification.Kind.ORDER_STATUS))["headline"], "Ta commande t'attend.")
        self.order.fulfillment = Order.Fulfillment.DELIVERY
        self.assertEqual(_email_context(self.notification(Notification.Kind.ORDER_STATUS))["headline"], "Ta commande est prête à partir.")

    def test_staff_email_keeps_its_title_without_steps(self):
        notification = self.notification(Notification.Kind.ORDER_RECEIVED, Notification.Audience.STAFF, f"Nouvelle commande · {self.order.number}")
        context = _email_context(notification)
        self.assertEqual((context["headline"], context["steps"]), ("Nouvelle commande", []))
        html = render_to_string("emails/notification.html", context)
        self.assertIn("Ouvrir dans la gestion", html)
        self.assertNotIn("L'équipe WESKA INK", html)

    def test_account_emails_share_the_layout(self):
        cases = {
            "emails/account_verification.html": {"user": self.user, "verification_url": f"{SITE}/v/abc/"},
            "emails/password_reset.html": {"user": self.user, "protocol": "https", "domain": "boutique.example", "uid": "MQ", "token": "abc"},
            "emails/email_change.html": {"user": self.user, "confirm_url": f"{SITE}/c/abc/", "new_email": "new@example.test"},
            "emails/security_notice.html": {"user": self.user, "subject": "Ton mot de passe a été modifié", "message": "…", "action_url": f"{SITE}/r/", "action_label": "Sécuriser mon compte"},
            "emails/contact_message.html": {"contact": {"full_name": "Awa", "email": "awa@example.test", "subject_label": "Question sur un motif", "message": "Bonjour"}},
        }
        for template, context in cases.items():
            html = render_to_string(template, context)
            self.assertIn("TATOUAGE ÉPHÉMÈRE", html, template)
            self.assertIn(f'href="{SITE}/boutique/"', html, template)
            self.assertIn("v:roundrect", html, template)  # Outlook-safe button
        self.assertIn("https://boutique.example/mon-compte/", render_to_string("emails/password_reset.html", cases["emails/password_reset.html"]))

    def test_password_change_sends_a_branded_security_notice(self):
        self.client.force_login(self.user)
        self.client.post(reverse("customer_portal:profile"), {
            "action": "password", "password-old_password": "Tatouage-Ephemere-2026",
            "password-new_password1": "Nouveau-Motif-2027", "password-new_password2": "Nouveau-Motif-2027",
        })
        message = mail.outbox[-1]
        html = message.alternatives[0][0]
        self.assertIn("Ton mot de passe a été modifié", html)
        self.assertIn(f"{SITE}{reverse('customer_portal:password_reset')}", html)


@override_settings(STORAGES=TEST_STORAGES, WESKA_SITE_URL=SITE)
class EmailPreviewTests(TestCase):
    def setUp(self):
        self.staff = make_staff(None, "core.view_sitecontent")
        self.client.force_login(self.staff)

    def test_gallery_without_orders_offers_account_emails_only(self):
        response = self.client.get(reverse("backoffice:email_previews"))
        self.assertContains(response, "Disponible après la première commande")
        self.assertEqual(response.context["current"], "verification")
        self.assertEqual(self.client.get(reverse("backoffice:email_preview_frame", args=["paiement-confirme"])).status_code, 404)

    def test_every_preview_renders_with_a_real_order_and_sends_nothing(self):
        order = create_pos_order([{"product": make_product(name="Rose sauvage", on_hand=5), "quantity": 1}], "CASH", self.staff, None)
        Order.objects.filter(pk=order.pk).update(channel=Order.Channel.WEB)
        status, notifications = order.status, Notification.objects.count()
        mail.outbox.clear()
        response = self.client.get(reverse("backoffice:email_previews"))
        self.assertContains(response, order.number)
        for group in response.context["groups"].values():
            for entry in group:
                frame = self.client.get(reverse("backoffice:email_preview_frame", args=[entry["slug"]]))
                self.assertEqual(frame.status_code, 200, entry["slug"])
                self.assertContains(frame, "TATOUAGE ÉPHÉMÈRE", msg_prefix=entry["slug"])
                self.assertEqual(frame["X-Frame-Options"], "SAMEORIGIN")
        order.refresh_from_db()
        self.assertEqual(order.status, status)  # previews never change the order
        self.assertEqual((len(mail.outbox), Notification.objects.count()), (0, notifications))

    def test_previews_are_for_managers_not_sales_operators(self):
        self.client.force_login(make_staff(None, "orders.view_order"))
        self.assertNotEqual(self.client.get(reverse("backoffice:email_previews")).status_code, 200)


@override_settings(STORAGES=TEST_STORAGES, WESKA_SITE_URL=SITE)
class LowStockEmailTests(TestCase):
    def test_low_stock_email_shows_the_figures_and_links_to_the_stock(self):
        product = make_product(name="Rose sauvage", on_hand=2)
        product.stock.alert_threshold = 3
        product.stock.save()
        notification = Notification(
            audience=Notification.Audience.STAFF, kind=Notification.Kind.LOW_STOCK, product=product,
            title="Stock bas · Rose sauvage", message="Stock bas.", target_path="/equipe/stock/?q=x",
        )
        context = _email_context(notification)
        self.assertEqual(context["headline"], "Rose sauvage : plus que 2 disponibles.")
        self.assertEqual(context["stock_figures"][0], ("Disponible", 2, True))
        html = render_to_string("emails/notification.html", context)
        self.assertIn("Voir le stock", html)
        self.assertIn("Seuil d&#x27;alerte", html)


@override_settings(EMAIL_BACKEND="django.core.mail.backends.smtp.EmailBackend", EMAIL_HOST="smtp.example.test", EMAIL_HOST_USER="contact@example.test", EMAIL_HOST_PASSWORD="x", STORAGES=TEST_STORAGES)
class SendPreviewCommandTests(TestCase):
    def test_sends_every_email_with_the_shop_templates(self):
        from unittest import mock

        from django.core.mail import EmailMultiAlternatives
        from django.core.management import call_command

        from backoffice.email_previews import preview_slugs

        staff = make_staff(None)
        order = create_pos_order([{"product": make_product(name="Rose sauvage", on_hand=5), "quantity": 1}], "CASH", staff, None)
        Order.objects.filter(pk=order.pk).update(channel=Order.Channel.WEB)
        sent = []
        with mock.patch.object(EmailMultiAlternatives, "send", lambda message, fail_silently=False: sent.append(message) or 1):
            call_command("send_notification_preview", to="test@example.test", cc=["copie@example.test"], all=True, suffix=" [Test]", stdout=io.StringIO())
        self.assertEqual(len(sent), len(preview_slugs()))
        for message in sent:
            self.assertTrue(message.subject.endswith(" [Test]"))
            self.assertEqual(message.cc, ["copie@example.test"])
            self.assertIn("TATOUAGE ÉPHÉMÈRE", message.alternatives[0][0])
            self.assertTrue(message.body.strip())

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_refuses_without_real_smtp(self):
        from django.core.management import CommandError, call_command

        with self.assertRaises(CommandError):
            call_command("send_notification_preview", to="test@example.test")
