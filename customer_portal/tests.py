import json
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from backoffice.models import Notification
from core.testing import TEST_STORAGES, make_product, make_staff
from customer_portal.privacy import ERASED_NAME, purge_expired_personal_data
from orders.models import Customer, Order
from orders.services import create_pos_order

User = get_user_model()


@override_settings(STORAGES=TEST_STORAGES)
class PrivacyTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("client", email="client@example.test", password="client-password-123")
        self.customer = Customer.objects.create(user=self.user, full_name="Camille", email="client@example.test", phone="0694")
        staff = make_staff()
        self.order = create_pos_order([{"product": make_product(), "quantity": 1}], "CASH", staff, self.customer)
        Order.objects.filter(pk=self.order.pk).update(status=Order.Status.COMPLETED, shipping_address="1 rue", shipping_city="Cayenne")
        self.client.force_login(self.user)

    def test_export_contains_profile_and_orders(self):
        response = self.client.get(reverse("customer_portal:privacy_export"))
        self.assertEqual(response.status_code, 200)
        self.assertIn("attachment", response["Content-Disposition"])
        data = json.loads(response.content)
        self.assertEqual(data["account"]["email"], "client@example.test")
        self.assertEqual(data["orders"][0]["number"], self.order.number)
        self.assertEqual(data["profiles"][0]["phone"], "0694")

    def test_account_deletion_anonymises_and_keeps_order(self):
        url = reverse("customer_portal:privacy")
        self.assertEqual(self.client.post(url, {"password": "wrong", "confirm": "on"}).status_code, 200)
        response = self.client.post(url, {"password": "client-password-123", "confirm": "on"})
        self.assertRedirects(response, reverse("home"))
        self.assertFalse(User.objects.filter(username="client").exists())
        self.customer.refresh_from_db()
        self.assertEqual((self.customer.full_name, self.customer.email, self.customer.phone, self.customer.user), (ERASED_NAME, "", "", None))
        self.order.refresh_from_db()
        self.assertEqual((self.order.shipping_address, self.order.total_cents > 0), ("", True))

    def test_deletion_refused_while_order_open(self):
        Order.objects.filter(pk=self.order.pk).update(status=Order.Status.PROCESSING)
        response = self.client.post(reverse("customer_portal:privacy"), {"password": "client-password-123", "confirm": "on"})
        self.assertContains(response, "commande est encore en cours")
        self.assertTrue(User.objects.filter(username="client").exists())

    def test_staff_can_erase_profile(self):
        staff = make_staff("rgpd", "orders.view_customer", "orders.change_customer", "orders.delete_customer")
        self.client.force_login(staff)
        url = reverse("backoffice:customer_detail", kwargs={"pk": self.customer.pk})
        self.assertContains(self.client.get(url), "Effacer les données personnelles")
        self.assertRedirects(self.client.post(url, {"action": "erase"}), url)
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.full_name, ERASED_NAME)
        self.assertFalse(User.objects.filter(username="client").exists())


class RetentionTests(TestCase):
    def test_purge_anonymises_inactive_guests_and_old_notifications(self):
        old = timezone.now() - timedelta(days=4 * 365)
        guest = Customer.objects.create(full_name="Ancien", email="old@example.test")
        Customer.objects.filter(pk=guest.pk).update(created_at=old)
        recent = Customer.objects.create(full_name="Récent", email="new@example.test")
        notice = Notification.objects.create(audience="STAFF", kind="LOW_STOCK", title="x", message="x", dedupe_key="k1")
        Notification.objects.filter(pk=notice.pk).update(created_at=old)
        abandoned = User.objects.create_user("abandoned", email="a@example.test", password="x-password-123", is_active=False)
        User.objects.filter(pk=abandoned.pk).update(date_joined=timezone.now() - timedelta(days=40))

        anonymised, deleted = purge_expired_personal_data()

        self.assertEqual((anonymised, deleted), (1, 1))
        guest.refresh_from_db()
        recent.refresh_from_db()
        self.assertEqual(guest.full_name, ERASED_NAME)
        self.assertEqual(recent.full_name, "Récent")
        self.assertFalse(User.objects.filter(pk=abandoned.pk).exists())


@override_settings(STORAGES=TEST_STORAGES, DEBUG=True)
class TestCustomerCommandTests(TestCase):
    def run_command(self, *args):
        import io

        from django.core.management import call_command

        out = io.StringIO()
        call_command("create_test_customer", *args, stdout=out)
        return out.getvalue()

    def test_creates_a_confirmed_account_that_can_log_in_and_resets_it(self):
        output = self.run_command("--password", "Tatouage-Test-2026")
        self.assertIn("client.test@example.com", output)
        response = self.client.post(reverse("customer_portal:login"), {"email": "client.test@example.com", "password": "Tatouage-Test-2026"})
        self.assertRedirects(response, reverse("customer_portal:orders"))
        self.run_command("--password", "Autre-Mot-2026!")
        self.assertEqual(Customer.objects.filter(email="client.test@example.com").count(), 1)
        self.assertTrue(get_user_model().objects.get(email="client.test@example.com").check_password("Autre-Mot-2026!"))

    def test_refuses_staff_addresses_and_production(self):
        from django.core.management.base import CommandError

        staff = make_staff()
        staff.email = "equipe@example.com"
        staff.save()
        with self.assertRaises(CommandError):
            self.run_command("--email", "equipe@example.com")
        with self.settings(DEBUG=False), self.assertRaises(CommandError):
            self.run_command()
