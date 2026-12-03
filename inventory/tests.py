import threading
import unittest
from datetime import timedelta
from io import StringIO

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import connection, connections
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from backoffice.models import Notification
from core.testing import TEST_STORAGES, make_product, make_staff
from inventory.models import StockItem, StockMovement, StockReservation
from inventory.services import (
    adjust_stock,
    consume_order_reservations,
    expire_stale_reservations,
    extend_order_reservations,
    release_order_reservations,
)
from orders.models import Customer, Order
from orders.services import create_web_order


def web_order(product, quantity=1):
    customer = Customer.objects.create(full_name="Client", email=f"c{product.pk}-{quantity}@example.test")
    return create_web_order(customer, [{"product": product, "quantity": quantity}], Order.Fulfillment.PICKUP)


@override_settings(STORAGES=TEST_STORAGES)
class ReservationLifecycleTests(TestCase):
    def setUp(self):
        self.product = make_product(on_hand=5, threshold=2)

    def stock(self):
        return StockItem.objects.get(product=self.product)

    def test_reserve_then_consume(self):
        order = web_order(self.product, 3)
        self.assertEqual((self.stock().quantity_reserved, self.stock().available), (3, 2))
        movements = consume_order_reservations(order, "WEB")
        self.assertEqual(len(movements), 1)
        self.assertEqual((self.stock().quantity_on_hand, self.stock().quantity_reserved), (2, 0))
        self.assertEqual(StockReservation.objects.get(order=order).status, StockReservation.Status.CONSUMED)
        with self.assertRaisesMessage(ValidationError, "incomplètes"):
            consume_order_reservations(order, "WEB")

    def test_reserving_more_than_available_fails_atomically(self):
        web_order(self.product, 4)
        with self.assertRaisesMessage(ValidationError, "Stock insuffisant"):
            web_order(self.product, 2)
        self.assertEqual(self.stock().quantity_reserved, 4)
        self.assertEqual(Order.objects.count(), 1)

    def test_low_stock_alert_when_crossing_threshold(self):
        make_staff("stock", "inventory.view_stockitem")
        web_order(self.product, 3)
        self.assertTrue(Notification.objects.filter(kind=Notification.Kind.LOW_STOCK, product=self.product).exists())

    def test_release_returns_stock_once(self):
        order = web_order(self.product, 2)
        self.assertEqual(release_order_reservations(order), 1)
        self.assertEqual(release_order_reservations(order), 0)
        self.assertEqual(self.stock().quantity_reserved, 0)

    def test_extend_only_live_complete_reservations(self):
        order = web_order(self.product, 1)
        until = timezone.now() + timedelta(hours=3)
        self.assertTrue(extend_order_reservations(order, until))
        self.assertEqual(StockReservation.objects.get(order=order).expires_at, until)
        release_order_reservations(order)
        self.assertFalse(extend_order_reservations(order, until))

    def test_adjust_stock_refuses_negative_availability(self):
        web_order(self.product, 4)
        with self.assertRaisesMessage(ValidationError, "négatif"):
            adjust_stock(self.product, -2, StockMovement.Type.ADJUSTMENT)
        adjust_stock(self.product, 3, StockMovement.Type.RECEIPT, reason="Livraison fournisseur")
        self.assertEqual(self.stock().quantity_on_hand, 8)


@override_settings(STORAGES=TEST_STORAGES)
class ExpireReservationsTests(TestCase):
    def test_expired_pending_orders_are_cancelled_and_stock_released(self):
        product = make_product(on_hand=5)
        expired = web_order(product, 2)
        live = web_order(product, 1)
        StockReservation.objects.filter(order=expired).update(expires_at=timezone.now() - timedelta(minutes=1))

        out = StringIO()
        call_command("expire_reservations", stdout=out)

        expired.refresh_from_db()
        live.refresh_from_db()
        self.assertEqual(expired.status, Order.Status.CANCELLED)
        self.assertEqual(live.status, Order.Status.PENDING)
        self.assertEqual(StockItem.objects.get(product=product).quantity_reserved, 1)
        self.assertIn("1 réservation", out.getvalue())
        self.assertEqual(expire_stale_reservations(), (0, 0))

    def test_paid_orders_are_never_expired(self):
        product = make_product(on_hand=5)
        order = web_order(product, 1)
        StockReservation.objects.filter(order=order).update(expires_at=timezone.now() - timedelta(minutes=1))
        Order.objects.filter(pk=order.pk).update(status=Order.Status.PAID)
        self.assertEqual(expire_stale_reservations(), (0, 0))


@unittest.skipUnless(connection.vendor == "postgresql", "Row locks are only meaningful on PostgreSQL (run in CI).")
@override_settings(STORAGES=TEST_STORAGES)
class ConcurrentReservationTests(TransactionTestCase):
    """Two customers racing for the last units: exactly one reservation may succeed."""

    def test_parallel_reservations_never_oversell(self):
        product = make_product(on_hand=3)
        customers = [Customer.objects.create(full_name=f"C{i}", email=f"race{i}@example.test") for i in range(6)]
        barrier = threading.Barrier(len(customers))
        results = []

        def attempt(customer):
            try:
                barrier.wait()
                create_web_order(customer, [{"product": product, "quantity": 1}], Order.Fulfillment.PICKUP)
                results.append("ok")
            except ValidationError:
                results.append("refused")
            finally:
                connections.close_all()

        threads = [threading.Thread(target=attempt, args=(customer,)) for customer in customers]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        stock = StockItem.objects.get(product=product)
        self.assertEqual(results.count("ok"), 3)
        self.assertEqual(stock.quantity_reserved, 3)
        self.assertEqual(stock.available, 0)
