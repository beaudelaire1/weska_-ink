from decimal import Decimal
from unittest import mock

import stripe
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.urls import reverse

from backoffice.models import Notification
from billing.models import CreditNote, Invoice
from billing.services import create_invoice_from_order, issue_invoice
from core.testing import TEST_STORAGES, make_invoice_settings, make_product, make_staff
from inventory.models import StockItem, StockMovement
from orders.models import Customer, Order, OrderStatusHistory
from orders.services import cancel_and_refund_order, create_pos_order, get_or_create_guest_customer, transition_order
from payments.models import Payment


class GuestCustomerUniquenessTests(TestCase):
    def test_database_refuses_two_guest_profiles_with_same_address(self):
        Customer.objects.create(full_name="A", email="same@example.test")
        with self.assertRaises(IntegrityError), transaction.atomic():
            Customer.objects.create(full_name="B", email="SAME@example.test")

    def test_guest_without_address_and_account_profiles_are_not_constrained(self):
        Customer.objects.create(full_name="A", email="")
        Customer.objects.create(full_name="B", email="")
        self.assertEqual(Customer.objects.count(), 2)

    def test_get_or_create_guest_is_idempotent(self):
        first, created = get_or_create_guest_customer(" Mixed@Example.test ", "Nom")
        second, created_again = get_or_create_guest_customer("mixed@example.test")
        self.assertTrue(created)
        self.assertFalse(created_again)
        self.assertEqual(first.pk, second.pk)
        with self.assertRaises(ValueError):
            get_or_create_guest_customer("")


class FakeSession(dict):
    def __getattr__(self, name):
        return self[name]


@override_settings(STORAGES=TEST_STORAGES, STRIPE_SECRET_KEY="sk_test_x")
class CheckoutFlowTests(TestCase):
    def setUp(self):
        self.product = make_product(price="9.00", on_hand=4)
        self.client.post(reverse("orders:cart_add", kwargs={"product_id": self.product.pk}), {"quantity": "2"})

    def checkout(self):
        return self.client.post(reverse("orders:checkout"), {
            "full_name": "Camille", "email": "Camille@Example.test", "phone": "0694", "fulfillment": Order.Fulfillment.PICKUP,
        })

    @mock.patch("stripe.checkout.Session.create", return_value=FakeSession(id="cs_1", url="https://checkout.stripe.test/cs_1"))
    def test_checkout_reserves_stock_and_redirects_to_stripe(self, _create):
        response = self.checkout()
        self.assertRedirects(response, "https://checkout.stripe.test/cs_1", fetch_redirect_response=False)
        order = Order.objects.get()
        self.assertEqual((order.status, order.total_cents, order.customer.email), (Order.Status.PENDING, 1800, "camille@example.test"))
        self.assertEqual(StockItem.objects.get(product=self.product).quantity_reserved, 2)
        self.assertEqual(self.client.session["weska_cart"], {})

    @mock.patch("stripe.checkout.Session.create", side_effect=stripe.APIConnectionError("down"))
    def test_stripe_failure_keeps_order_payable_from_confirmation(self, create):
        response = self.checkout()
        order = Order.objects.get()
        confirmation = reverse("orders:confirmation", kwargs={"number": order.number})
        self.assertRedirects(response, confirmation)
        page = self.client.get(confirmation)
        self.assertContains(page, "Payer ma commande")

        create.side_effect = None
        create.return_value = FakeSession(id="cs_2", url="https://checkout.stripe.test/cs_2")
        response = self.client.post(reverse("orders:pay", kwargs={"number": order.number}))
        self.assertRedirects(response, "https://checkout.stripe.test/cs_2", fetch_redirect_response=False)

    @mock.patch("stripe.checkout.Session.create", return_value=FakeSession(id="cs_1", url="https://checkout.stripe.test/cs_1"))
    def test_returning_from_stripe_shows_verification_and_paid_orders_cannot_be_paid_again(self, _create):
        self.checkout()
        order = Order.objects.get()
        page = self.client.get(reverse("orders:confirmation", kwargs={"number": order.number}) + "?session_id=cs_1")
        self.assertContains(page, "Nous vérifions")
        self.assertNotContains(page, "Payer ma commande")
        Order.objects.filter(pk=order.pk).update(status=Order.Status.PAID)
        response = self.client.post(reverse("orders:pay", kwargs={"number": order.number}))
        self.assertRedirects(response, reverse("orders:confirmation", kwargs={"number": order.number}))

    def test_checkout_reuses_guest_profile(self):
        Customer.objects.create(full_name="Ancien nom", email="camille@example.test")
        with override_settings(STRIPE_SECRET_KEY=""):
            self.checkout()
        self.assertEqual(Customer.objects.count(), 1)
        self.assertEqual(Customer.objects.get().full_name, "Camille")

    def test_empty_cart_redirects_to_catalog(self):
        self.client.post(reverse("orders:cart_remove", kwargs={"product_id": self.product.pk}))
        self.assertRedirects(self.client.get(reverse("orders:checkout")), reverse("catalog:list"), fetch_redirect_response=False)


@override_settings(STORAGES=TEST_STORAGES, STRIPE_SECRET_KEY="sk_test_x")
class CancelAndRefundTests(TestCase):
    def setUp(self):
        self.staff = make_staff("manager", "orders.view_order", "orders.change_order", superuser=False)
        self.product = make_product(price="10.00", on_hand=5)

    def stock(self):
        return StockItem.objects.get(product=self.product)

    def pos_order(self):
        return create_pos_order([{"product": self.product, "quantity": 2}], "CASH", self.staff)

    def test_pos_order_refund_restocks_and_credits_issued_invoice(self):
        make_invoice_settings()
        order = self.pos_order()
        invoice = create_invoice_from_order(order_id=order.pk)
        invoice.buyer_name, invoice.buyer_address = "Client", "Adresse"
        invoice.save()
        invoice.lines.update(tax_rate=Decimal("20"))
        issue_invoice(invoice_id=invoice.pk)

        cancel_and_refund_order(order, self.staff, "Erreur de caisse")

        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.REFUNDED)
        self.assertEqual(self.stock().quantity_on_hand, 5)
        self.assertTrue(StockMovement.objects.filter(order=order, movement_type=StockMovement.Type.CANCELLATION, quantity_delta=2).exists())
        note = CreditNote.objects.get(invoice=invoice)
        self.assertEqual(note.amount_cents, 2000)
        self.assertIn("comptoir", Notification.objects.filter(kind=Notification.Kind.ORDER_REFUNDED).first().message)
        # Idempotent: a second call does nothing.
        cancel_and_refund_order(order, self.staff, "Encore")
        self.assertEqual(CreditNote.objects.count(), 1)

    def test_refund_without_restock_and_with_draft_invoice(self):
        order = self.pos_order()
        create_invoice_from_order(order_id=order.pk)
        cancel_and_refund_order(order, self.staff, "Articles abîmés", restock=False)
        self.assertEqual(self.stock().quantity_on_hand, 3)
        self.assertFalse(Invoice.objects.exists())

    @mock.patch("stripe.Refund.create", return_value={"id": "re_1"})
    def test_card_payment_is_refunded_through_stripe(self, refund):
        order = self.pos_order()
        Order.objects.filter(pk=order.pk).update(channel=Order.Channel.WEB)
        Payment.objects.create(order=order, external_id="cs_1", amount_cents=2000, status=Payment.Status.PAID, payment_intent_id="pi_1")
        cancel_and_refund_order(order, self.staff, "Demande client")
        refund.assert_called_once()
        self.assertEqual(Payment.objects.get().status, Payment.Status.REFUNDED)
        self.assertTrue(OrderStatusHistory.objects.filter(order=order, new_status=Order.Status.REFUNDED).exists())

    @mock.patch("stripe.Refund.create", side_effect=stripe.InvalidRequestError("no", None))
    def test_stripe_refusal_leaves_order_untouched(self, _refund):
        order = self.pos_order()
        Payment.objects.create(order=order, external_id="cs_1", amount_cents=2000, status=Payment.Status.PAID, payment_intent_id="pi_1")
        with self.assertRaises(ValidationError):
            cancel_and_refund_order(order, self.staff, "Demande client")
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.PAID)
        self.assertEqual(self.stock().quantity_on_hand, 3)

    def test_refund_rules(self):
        order = self.pos_order()
        with self.assertRaisesMessage(ValidationError, "motif"):
            cancel_and_refund_order(order, self.staff, " ")
        transition_order(order, Order.Status.COMPLETED, self.staff)
        with self.assertRaisesMessage(ValidationError, "ne peut pas"):
            cancel_and_refund_order(order, self.staff, "Trop tard")

    def test_backoffice_refund_form(self):
        order = self.pos_order()
        self.client.force_login(self.staff)
        url = reverse("backoffice:order_detail", kwargs={"number": order.number})
        self.assertContains(self.client.get(url), "Annuler et rembourser")
        response = self.client.post(url, {"action": "refund", "reason": "Demande client", "restock": "on"})
        self.assertEqual(response.status_code, 200)  # confirmation box not ticked
        response = self.client.post(url, {"action": "refund", "reason": "Demande client", "restock": "on", "confirm": "on"})
        self.assertRedirects(response, url)
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.REFUNDED)
        self.assertNotContains(self.client.get(url), "Annuler et rembourser")
