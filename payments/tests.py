from datetime import timedelta
from unittest import mock

import stripe
from django.core.exceptions import ValidationError
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from backoffice.models import Notification
from core.testing import TEST_STORAGES, make_product, make_staff
from inventory.models import StockMovement, StockReservation
from orders.models import Customer, Order
from orders.services import create_web_order
from payments.models import Payment, PaymentEvent
from payments.services import create_checkout_session, process_stripe_event, refund_order_payment


def web_order(product, quantity=1, email="client@example.test"):
    customer = Customer.objects.create(full_name="Client Web", email=email)
    return create_web_order(customer, [{"product": product, "quantity": quantity}], Order.Fulfillment.PICKUP)


def completed_event(order, event_id="evt_paid", amount=None, currency="eur", metadata=None, payment_status="paid"):
    return {
        "id": event_id,
        "type": "checkout.session.completed",
        "data": {"object": {
            "id": "cs_test_1", "payment_status": payment_status, "amount_total": order.total_cents if amount is None else amount,
            "currency": currency, "payment_intent": "pi_test_1",
            "metadata": {"order_number": order.number} if metadata is None else metadata,
        }},
    }


def expired_event(order, event_id="evt_expired", session_id="cs_test_1"):
    return {"id": event_id, "type": "checkout.session.expired", "data": {"object": {"id": session_id, "metadata": {"order_number": order.number}}}}


@override_settings(STORAGES=TEST_STORAGES, STRIPE_SECRET_KEY="sk_test_x")
class StripeWebhookProcessingTests(TestCase):
    def setUp(self):
        make_staff("ops", "orders.view_order", "orders.change_order", email="ops@example.test")
        self.product = make_product(price="15.00", on_hand=4)
        self.order = web_order(self.product, 2)
        Payment.objects.create(order=self.order, external_id="cs_test_1", amount_cents=self.order.total_cents, expires_at=timezone.now() + timedelta(minutes=30))

    def stock(self):
        self.product.stock.refresh_from_db()
        return self.product.stock

    def test_paid_event_consumes_reservation_and_marks_order_paid(self):
        self.assertTrue(process_stripe_event(completed_event(self.order)))
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, Order.Status.PAID)
        self.assertEqual((self.stock().quantity_on_hand, self.stock().quantity_reserved), (2, 0))
        payment = Payment.objects.get(order=self.order)
        self.assertEqual((payment.status, payment.payment_intent_id), (Payment.Status.PAID, "pi_test_1"))
        self.assertTrue(StockMovement.objects.filter(order=self.order, movement_type=StockMovement.Type.WEB_SALE, quantity_delta=-2).exists())

    def test_replayed_event_is_processed_once(self):
        process_stripe_event(completed_event(self.order))
        self.assertFalse(process_stripe_event(completed_event(self.order)))
        self.assertEqual(self.stock().quantity_on_hand, 2)
        self.assertEqual(PaymentEvent.objects.count(), 1)

    def test_second_event_for_already_paid_order_changes_nothing(self):
        process_stripe_event(completed_event(self.order))
        process_stripe_event(completed_event(self.order, event_id="evt_paid_again"))
        self.assertEqual(self.stock().quantity_on_hand, 2)

    def test_wrong_amount_or_currency_is_rejected_and_reported(self):
        self.assertFalse(process_stripe_event(completed_event(self.order, amount=1)))
        self.assertFalse(process_stripe_event(completed_event(self.order, event_id="evt_usd", currency="usd")))
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, Order.Status.PENDING)
        self.assertIn("montant", PaymentEvent.objects.get(provider_event_id="evt_paid").processing_error)
        self.assertTrue(Notification.objects.filter(kind=Notification.Kind.PAYMENT_ATTENTION, order=self.order).exists())

    def test_event_without_order_metadata_is_ignored_with_alert(self):
        """Regression: a payment link without metadata raised KeyError and a 500."""
        self.assertFalse(process_stripe_event(completed_event(self.order, metadata={})))
        record = PaymentEvent.objects.get()
        self.assertIsNotNone(record.processed_at)
        self.assertIn("sans commande", record.processing_error)
        self.assertTrue(Notification.objects.filter(kind=Notification.Kind.PAYMENT_ATTENTION).exists())

    def test_unpaid_completion_and_unknown_types_are_ignored(self):
        self.assertFalse(process_stripe_event(completed_event(self.order, payment_status="unpaid")))
        self.assertFalse(process_stripe_event({"id": "evt_other", "type": "charge.succeeded", "data": {"object": {}}}))
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, Order.Status.PENDING)

    def test_payment_on_cancelled_order_alerts_team(self):
        Order.objects.filter(pk=self.order.pk).update(status=Order.Status.CANCELLED)
        self.assertFalse(process_stripe_event(completed_event(self.order)))
        alert = Notification.objects.get(kind=Notification.Kind.PAYMENT_ATTENTION, recipient_user__username="ops")
        self.assertIn("pi_test_1", alert.message)
        self.assertEqual(Payment.objects.get(order=self.order).status, Payment.Status.PAID)

    def test_expired_session_cancels_order_and_releases_stock(self):
        process_stripe_event(expired_event(self.order))
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, Order.Status.CANCELLED)
        self.assertEqual(self.stock().quantity_reserved, 0)
        self.assertEqual(Payment.objects.get(order=self.order).status, Payment.Status.FAILED)

    def test_expired_old_session_keeps_order_when_a_newer_one_is_open(self):
        Payment.objects.create(order=self.order, external_id="cs_test_2", amount_cents=self.order.total_cents, expires_at=timezone.now() + timedelta(minutes=30))
        process_stripe_event(expired_event(self.order, session_id="cs_test_1"))
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, Order.Status.PENDING)
        self.assertEqual(self.stock().quantity_reserved, 2)


@override_settings(STORAGES=TEST_STORAGES, STRIPE_WEBHOOK_SECRET="whsec_test")
class StripeWebhookViewTests(TestCase):
    def post(self):
        return self.client.post(reverse("payments:stripe_webhook"), data=b"{}", content_type="application/json", HTTP_STRIPE_SIGNATURE="t=1,v1=x")

    def test_bad_signature_is_rejected(self):
        with mock.patch("stripe.Webhook.construct_event", side_effect=stripe.SignatureVerificationError("bad", "sig")):
            self.assertEqual(self.post().status_code, 400)

    @override_settings(STRIPE_WEBHOOK_SECRET="")
    def test_unconfigured_webhook_answers_503(self):
        self.assertEqual(self.post().status_code, 503)

    def test_processing_error_answers_500_and_alerts_once(self):
        make_staff("ops", "orders.change_order")
        event = mock.Mock()
        event.to_dict_recursive.return_value = {"id": "evt_boom", "type": "checkout.session.completed", "data": {"object": {}}}
        with mock.patch("stripe.Webhook.construct_event", return_value=event), \
                mock.patch("payments.views.process_stripe_event", side_effect=RuntimeError("boom")):
            self.assertEqual(self.post().status_code, 500)
            self.assertEqual(self.post().status_code, 500)
        self.assertEqual(Notification.objects.filter(kind=Notification.Kind.OPERATIONS_ALERT).count(), 1)

    def test_valid_event_answers_200(self):
        event = mock.Mock()
        event.to_dict_recursive.return_value = {"id": "evt_ok", "type": "customer.created", "data": {"object": {}}}
        with mock.patch("stripe.Webhook.construct_event", return_value=event):
            self.assertEqual(self.post().status_code, 200)
        self.assertTrue(PaymentEvent.objects.filter(provider_event_id="evt_ok").exists())


class FakeSession(dict):
    def __getattr__(self, name):
        return self[name]


@override_settings(STORAGES=TEST_STORAGES, STRIPE_SECRET_KEY="sk_test_x")
class CheckoutSessionTests(TestCase):
    def setUp(self):
        self.product = make_product(price="10.00", on_hand=3)
        self.order = web_order(self.product)
        self.request = RequestFactory().get("/")

    @mock.patch("stripe.checkout.Session.create")
    def test_session_uses_server_amounts_and_is_reused_while_open(self, create):
        create.return_value = FakeSession(id="cs_1", client_secret="cs_1_secret_abc")
        secret = create_checkout_session(self.order, self.request)
        self.assertEqual(secret, "cs_1_secret_abc")
        kwargs = create.call_args.kwargs
        self.assertEqual(kwargs["ui_mode"], "custom")
        self.assertEqual(kwargs["return_url"], f"http://testserver/commande/confirmation/{self.order.number}/?session_id={{CHECKOUT_SESSION_ID}}")
        self.assertNotIn("success_url", kwargs)
        self.assertEqual(kwargs["line_items"][0]["price_data"]["unit_amount"], 1000)
        self.assertEqual(kwargs["metadata"], {"order_number": self.order.number})
        self.assertTrue(kwargs["idempotency_key"].endswith("-1"))
        self.assertEqual(create_checkout_session(self.order, self.request), secret)
        self.assertEqual(create.call_count, 1)
        reservation = StockReservation.objects.get(order=self.order)
        self.assertGreater(reservation.expires_at, Payment.objects.get().expires_at)

    @mock.patch("stripe.checkout.Session.create")
    def test_new_attempt_after_expiry_uses_new_idempotency_key(self, create):
        create.return_value = FakeSession(id="cs_1", client_secret="cs_1_secret")
        create_checkout_session(self.order, self.request)
        Payment.objects.update(expires_at=timezone.now() - timedelta(minutes=1))
        create.return_value = FakeSession(id="cs_2", client_secret="cs_2_secret")
        self.assertEqual(create_checkout_session(self.order, self.request), "cs_2_secret")
        self.assertTrue(create.call_args.kwargs["idempotency_key"].endswith("-2"))
        self.assertEqual(Payment.objects.get(external_id="cs_1").status, Payment.Status.FAILED)

    def test_refuses_orders_without_live_reservation_or_not_pending(self):
        StockReservation.objects.update(status=StockReservation.Status.RELEASED)
        with self.assertRaisesMessage(ValidationError, "expiré"):
            create_checkout_session(self.order, self.request)
        Order.objects.filter(pk=self.order.pk).update(status=Order.Status.PAID)
        self.order.refresh_from_db()
        with self.assertRaises(ValidationError):
            create_checkout_session(self.order, self.request)

    @override_settings(STRIPE_SECRET_KEY="")
    def test_returns_none_without_stripe(self):
        self.assertIsNone(create_checkout_session(self.order, self.request))


@override_settings(STORAGES=TEST_STORAGES, STRIPE_SECRET_KEY="sk_test_x")
class RefundTests(TestCase):
    def setUp(self):
        self.order = web_order(make_product(price="10.00"))
        Payment.objects.create(order=self.order, external_id="cs_1", amount_cents=1000, status=Payment.Status.PAID, payment_intent_id="pi_1")

    @mock.patch("stripe.Refund.create", return_value={"id": "re_1"})
    def test_refund_is_idempotent(self, create):
        self.assertEqual(refund_order_payment(self.order), "re_1")
        self.assertEqual(refund_order_payment(self.order), "re_1")
        self.assertEqual(create.call_count, 1)
        self.assertEqual(create.call_args.kwargs["idempotency_key"], f"weska-refund-{self.order.number}")
        self.assertEqual(create.call_args.kwargs["amount"], 1000)

    @mock.patch("stripe.checkout.Session.retrieve", return_value={"payment_intent": "pi_from_session"})
    @mock.patch("stripe.Refund.create", return_value={"id": "re_2"})
    def test_refund_finds_payment_intent_from_session(self, create, _retrieve):
        Payment.objects.update(payment_intent_id="")
        refund_order_payment(self.order)
        self.assertEqual(create.call_args.kwargs["payment_intent"], "pi_from_session")

    @mock.patch("stripe.Refund.create", side_effect=stripe.InvalidRequestError("refused", None))
    def test_stripe_refusal_becomes_validation_error(self, _create):
        with self.assertRaisesMessage(ValidationError, "Stripe a refusé"):
            refund_order_payment(self.order)
        self.assertEqual(Payment.objects.get().status, Payment.Status.PAID)

    def test_refund_requires_a_confirmed_payment(self):
        Payment.objects.update(status=Payment.Status.CREATED)
        with self.assertRaisesMessage(ValidationError, "Aucun paiement"):
            refund_order_payment(self.order)
