from django.db import IntegrityError, transaction
from django.test import TestCase

from orders.models import Customer
from orders.services import get_or_create_guest_customer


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
