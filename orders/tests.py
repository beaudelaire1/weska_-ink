from datetime import timedelta
from decimal import Decimal
from unittest import mock

import stripe
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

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

    @mock.patch("stripe.checkout.Session.create", return_value=FakeSession(id="cs_1", client_secret="cs_1_secret_abc"))
    def test_checkout_reserves_stock_and_opens_the_payment_page(self, _create):
        response = self.checkout()
        order = Order.objects.get()
        self.assertRedirects(response, reverse("orders:payment", kwargs={"number": order.number}), fetch_redirect_response=False)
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
        self.assertContains(page, "Il reste le paiement")

        create.side_effect = None
        create.return_value = FakeSession(id="cs_2", client_secret="cs_2_secret_abc")
        response = self.client.post(reverse("orders:pay", kwargs={"number": order.number}))
        self.assertRedirects(response, reverse("orders:payment", kwargs={"number": order.number}), fetch_redirect_response=False)

    @mock.patch("stripe.checkout.Session.create", return_value=FakeSession(id="cs_1", client_secret="cs_1_secret_abc"))
    def test_returning_from_stripe_shows_verification_and_paid_orders_cannot_be_paid_again(self, _create):
        self.checkout()
        order = Order.objects.get()
        page = self.client.get(reverse("orders:confirmation", kwargs={"number": order.number}) + "?session_id=cs_1")
        self.assertContains(page, "Paiement en cours de vérification")
        self.assertNotContains(page, "Il reste le paiement")
        Order.objects.filter(pk=order.pk).update(status=Order.Status.PAID)
        response = self.client.post(reverse("orders:pay", kwargs={"number": order.number}))
        self.assertRedirects(response, reverse("orders:confirmation", kwargs={"number": order.number}))

    @override_settings(STRIPE_PUBLISHABLE_KEY="pk_test_x")
    @mock.patch("stripe.checkout.Session.create", return_value=FakeSession(id="cs_1", client_secret="cs_1_secret_abc"))
    def test_payment_page_embeds_the_session_and_is_never_cached(self, _create):
        self.checkout()
        order = Order.objects.get()
        page = self.client.get(reverse("orders:payment", kwargs={"number": order.number}))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "cs_1_secret_abc")
        self.assertContains(page, "pk_test_x")
        self.assertContains(page, "https://js.stripe.com/clover/stripe.js")
        self.assertContains(page, "Payer 18,00")
        self.assertEqual(page["Cache-Control"], "no-store")
        self.assertEqual(page["Referrer-Policy"], "same-origin")

    @override_settings(STRIPE_PUBLISHABLE_KEY="pk_test_x")
    @mock.patch("stripe.checkout.Session.create", return_value=FakeSession(id="cs_1", client_secret="cs_1_secret_abc"))
    def test_payment_page_hands_over_when_nothing_is_left_to_pay(self, _create):
        self.checkout()
        order = Order.objects.get()
        payment_url = reverse("orders:payment", kwargs={"number": order.number})
        confirmation = reverse("orders:confirmation", kwargs={"number": order.number})
        order.payments.update(expires_at=timezone.now() - timedelta(minutes=1))
        self.assertRedirects(self.client.get(payment_url), confirmation)
        order.payments.update(expires_at=timezone.now() + timedelta(minutes=30))
        Order.objects.filter(pk=order.pk).update(status=Order.Status.PAID)
        self.assertRedirects(self.client.get(payment_url), confirmation)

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
        transition_order(order, Order.Status.PROCESSING, self.staff)
        with self.assertRaisesMessage(ValidationError, "la préparation a commencé"):
            cancel_and_refund_order(order, self.staff, "En préparation")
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

    def test_backoffice_hides_refund_once_preparation_started(self):
        order = self.pos_order()
        transition_order(order, Order.Status.PROCESSING, self.staff)
        self.client.force_login(self.staff)
        url = reverse("backoffice:order_detail", kwargs={"number": order.number})
        response = self.client.get(url)
        self.assertContains(response, "La préparation a commencé")
        self.assertNotContains(response, 'value="refund"')
        self.client.post(url, {"action": "refund", "reason": "Demande client", "restock": "on", "confirm": "on"})
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.PROCESSING)


@override_settings(STORAGES=TEST_STORAGES, STRIPE_SECRET_KEY="")
class CartTests(TestCase):
    HX = {"HTTP_HX_REQUEST": "true"}

    def setUp(self):
        self.rose = make_product(name="Rose", price="18.00", on_hand=3)
        self.lune = make_product(name="Lune", price="14.00", on_hand=10)

    def add(self, product, quantity=1, **extra):
        return self.client.post(reverse("orders:cart_add", kwargs={"product_id": product.pk}), {"quantity": str(quantity)}, **extra)

    def test_add_over_stock_is_capped_and_reported(self):
        response = self.add(self.rose, 2, **self.HX)
        self.assertIn('"added": 2', response["HX-Trigger"])
        self.assertContains(response, "Ajouté au panier")
        response = self.add(self.rose, 5, **self.HX)
        self.assertIn('"added": 1', response["HX-Trigger"])
        response = self.add(self.rose, 1, **self.HX)
        self.assertIn('"added": 0', response["HX-Trigger"])
        self.assertIn('"level": "warning"', response["HX-Trigger"])
        self.assertContains(response, "Stock maximum atteint")
        self.assertEqual(self.client.session["weska_cart"], {str(self.rose.pk): 3})

    def test_out_of_stock_product_is_not_stored(self):
        empty = make_product(name="Épuisé", on_hand=0)
        self.add(empty)
        self.assertNotIn(str(empty.pk), self.client.session.get("weska_cart", {}))

    def test_cart_keeps_insertion_order_and_updates_header_count(self):
        self.add(self.lune)
        self.add(self.rose)
        page = self.client.get(reverse("orders:cart"))
        self.assertEqual([line.product for line in page.context["cart"].items], [self.lune, self.rose])
        response = self.client.post(reverse("orders:cart_update", kwargs={"product_id": self.lune.pk}), {"quantity": "3"}, **self.HX)
        self.assertContains(response, 'id="cart-indicator" href="/commande/panier/" hx-swap-oob="true"')
        self.assertContains(response, "data-cart-count>4</b>", html=False)

    def test_sold_out_item_is_removed_with_a_notice(self):
        self.add(self.rose, 2)
        StockItem.objects.filter(product=self.rose).update(quantity_on_hand=1)
        page = self.client.get(reverse("orders:cart"))
        self.assertContains(page, "la quantité a été ajustée")
        self.assertEqual(self.client.session["weska_cart"], {str(self.rose.pk): 1})
        StockItem.objects.filter(product=self.rose).update(quantity_on_hand=0)
        page = self.client.get(reverse("orders:cart"))
        self.assertContains(page, "n&#x27;est plus disponible")
        self.assertContains(page, "Ton panier est vide.")

    def test_update_and_remove_require_post(self):
        self.assertEqual(self.client.get(reverse("orders:cart_remove", kwargs={"product_id": self.rose.pk})).status_code, 405)

    def test_checkout_offers_pickup_and_delivery_with_distinct_labels(self):
        from orders.models import DeliveryZone

        DeliveryZone.objects.create(name="Île de Cayenne", communes="Cayenne", fee_cents=500)
        self.add(self.lune)
        page = self.client.get(reverse("orders:checkout"))
        self.assertContains(page, "<b>Retrait</b>", html=False)
        self.assertContains(page, "<b>Livraison</b>", html=False)
        self.assertContains(page, 'value="PICKUP"')
        self.assertContains(page, "checked", count=1)
