from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from core.testing import TEST_STORAGES, make_product, make_staff
from inventory.models import StockMovement
from orders.models import Customer, Order
from orders.services import resolve_pos_customer


@override_settings(STORAGES=TEST_STORAGES, WESKA_POS_PAYMENT_METHODS=["CASH", "CARD"])
class POSSaleTests(TestCase):
    def setUp(self):
        self.staff = make_staff("cashier", "orders.add_order", "orders.view_order")
        self.client.force_login(self.staff)
        self.product = make_product(price="8.00", on_hand=5, threshold=1)

    def sell(self, quantity=1, **customer):
        return self.client.post(reverse("pos:sale"), {
            f"qty_{self.product.pk}": str(quantity), "payment_method": "CASH",
            "full_name": customer.get("full_name", ""), "email": customer.get("email", ""), "phone": customer.get("phone", ""),
        })

    def test_sale_decrements_stock_and_records_movement(self):
        response = self.sell(2)
        order = Order.objects.get(channel=Order.Channel.POS)
        self.assertRedirects(response, reverse("pos:receipt", kwargs={"number": order.number}))
        self.assertEqual(order.status, Order.Status.PAID)
        self.assertEqual(order.total_cents, 1600)
        self.product.stock.refresh_from_db()
        self.assertEqual(self.product.stock.quantity_on_hand, 3)
        movement = StockMovement.objects.get(order=order)
        self.assertEqual((movement.movement_type, movement.quantity_delta), (StockMovement.Type.POS_SALE, -2))
        self.assertContains(self.client.get(reverse("pos:receipt", kwargs={"number": order.number})), order.number)

    def test_sale_refuses_more_than_available(self):
        response = self.sell(6)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Stock insuffisant")
        self.assertFalse(Order.objects.exists())
        self.product.stock.refresh_from_db()
        self.assertEqual(self.product.stock.quantity_on_hand, 5)

    def test_sale_without_articles_is_refused(self):
        response = self.sell(0)
        self.assertContains(response, "Sélectionnez au moins un article")

    def test_email_on_two_profiles_no_longer_crashes(self):
        """Regression: a guest profile plus an unverified account with the same address raised MultipleObjectsReturned."""
        guest = Customer.objects.create(full_name="Invitée", email="dup@example.test")
        account = get_user_model().objects.create_user("dup", email="dup@example.test", password="x-password-123", is_active=False)
        Customer.objects.create(full_name="Compte non vérifié", email="dup@example.test", user=account)

        response = self.sell(1, email="DUP@example.test", full_name="Dup")

        order = Order.objects.get(channel=Order.Channel.POS)
        self.assertRedirects(response, reverse("pos:receipt", kwargs={"number": order.number}))
        self.assertEqual(order.customer, guest)

    def test_sale_prefers_verified_account_profile(self):
        account = get_user_model().objects.create_user("verified", email="v@example.test", password="x-password-123")
        profile = Customer.objects.create(full_name="Vérifiée", email="v@example.test", user=account)
        Customer.objects.create(full_name="Ancienne fiche invitée", email="v@example.test")
        self.sell(1, email="v@example.test")
        self.assertEqual(Order.objects.get().customer, profile)

    def test_anonymous_and_name_only_sales(self):
        self.sell(1)
        self.assertIsNone(Order.objects.get().customer)
        self.sell(1, full_name="Sans e-mail", phone="0694")
        self.assertEqual(Order.objects.exclude(customer=None).get().customer.full_name, "Sans e-mail")

    def test_staff_without_permission_cannot_sell(self):
        self.client.force_login(make_staff("viewer", "orders.view_order"))
        self.assertEqual(self.client.get(reverse("pos:sale")).status_code, 302)


class ResolvePOSCustomerTests(TestCase):
    def test_creates_one_guest_profile_per_address_and_fills_blanks(self):
        first = resolve_pos_customer("New@Example.test")
        second = resolve_pos_customer("new@example.test", "Nouvelle cliente", "0694")
        self.assertEqual(first.pk, second.pk)
        second.refresh_from_db()
        self.assertEqual((second.email, second.full_name, second.phone), ("new@example.test", "Nouvelle cliente", "0694"))
        self.assertIsNone(resolve_pos_customer())
