"""Signed-in customer area: every screen, order tracking, addresses, profile, preferences, data rights."""
import json

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse

from core.testing import TEST_STORAGES, make_product, make_staff
from orders.cart import Cart
from orders.models import Customer, CustomerAddress, DeliveryZone, Order
from orders.progress import order_steps
from orders.services import create_pos_order, transition_order

User = get_user_model()
PASSWORD = "Tatouage-Ephemere-2026"


@override_settings(STORAGES=TEST_STORAGES)
class AccountTestCase(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("client-a", email="awa@example.test", password=PASSWORD, first_name="Awa")
        self.customer = Customer.objects.create(user=self.user, full_name="Awa Test", email="awa@example.test", phone="0694")
        self.staff = make_staff()
        self.product = make_product(name="Rose sauvage", on_hand=5)
        self.client.force_login(self.user)

    def order(self, status=Order.Status.PAID, quantity=1, customer=None):
        order = create_pos_order([{"product": self.product, "quantity": quantity}], "CASH", self.staff, customer or self.customer)
        Order.objects.filter(pk=order.pk).update(status=status, channel=Order.Channel.WEB)
        order.refresh_from_db()
        return order


class ScreensTests(AccountTestCase):
    def test_every_screen_renders_inside_the_account_shell(self):
        order = self.order()
        CustomerAddress.objects.create(customer=self.customer, label="Maison", recipient_name="Awa", address="1 rue", postal_code="97300", city="Cayenne", is_default=True)
        for name, kwargs in [
            ("home", {}), ("orders", {}), ("order_detail", {"number": order.number}), ("addresses", {}), ("address_create", {}),
            ("profile", {}), ("preferences", {}), ("notifications", {}), ("privacy", {}),
        ]:
            response = self.client.get(reverse(f"customer_portal:{name}", kwargs=kwargs))
            self.assertEqual(response.status_code, 200, name)
            self.assertContains(response, 'class="account-nav glass-panel"', msg_prefix=name)
            self.assertContains(response, 'aria-current="page"', msg_prefix=name)

    def test_dashboard_highlights_the_current_order_and_empty_states(self):
        response = self.client.get(reverse("customer_portal:home"))
        self.assertContains(response, "Aucune commande en cours")
        self.assertContains(self.client.get(reverse("customer_portal:orders")), "Pas encore de commande")
        self.assertContains(self.client.get(reverse("customer_portal:addresses")), "Aucune adresse enregistrée")
        order = self.order(Order.Status.PROCESSING)
        response = self.client.get(reverse("customer_portal:home"))
        self.assertEqual(response.context["current_order"], order)
        self.assertContains(response, "Suivre ma commande")

    def test_anonymous_visitors_are_sent_to_the_login(self):
        self.client.logout()
        self.assertRedirects(self.client.get(reverse("customer_portal:home")), reverse("customer_portal:login"))
        response = self.client.get(reverse("customer_portal:addresses"))
        self.assertEqual(response.status_code, 302)

    def test_a_customer_never_sees_another_customer_order(self):
        other = Customer.objects.create(full_name="Autre", email="autre@example.test")
        order = self.order(customer=other)
        self.assertEqual(self.client.get(reverse("customer_portal:order_detail", kwargs={"number": order.number})).status_code, 404)


class OrderTrackingTests(AccountTestCase):
    def test_steps_follow_the_status_and_the_fulfillment(self):
        order = self.order(Order.Status.PAID)
        self.assertEqual([step["state"] for step in order_steps(order)], ["current", "upcoming", "upcoming", "upcoming"])
        transition_order(order, Order.Status.PROCESSING, self.staff)
        transition_order(order, Order.Status.READY, self.staff)
        order.refresh_from_db()
        steps = order_steps(order)
        self.assertEqual([step["state"] for step in steps], ["done", "done", "current", "upcoming"])
        self.assertEqual(steps[2]["label"], "Prête à retirer")
        self.assertIsNotNone(steps[2]["date"])
        transition_order(order, Order.Status.COMPLETED, self.staff)
        order.refresh_from_db()
        self.assertEqual([step["state"] for step in order_steps(order)], ["done"] * 4)
        order.fulfillment = Order.Fulfillment.DELIVERY
        self.assertEqual(order_steps(order)[-1]["label"], "Livrée")
        order.status = Order.Status.REFUNDED
        self.assertEqual(order_steps(order), [])

    def test_filters_and_pending_payment(self):
        self.order(Order.Status.COMPLETED)
        pending = self.order(Order.Status.PENDING)
        response = self.client.get(reverse("customer_portal:orders") + "?filtre=terminees")
        self.assertEqual(len(response.context["orders"]), 1)
        self.assertEqual(dict((key, count) for key, _, count in response.context["tabs"])["en-cours"], 1)
        detail = self.client.get(reverse("customer_portal:order_detail", kwargs={"number": pending.number}))
        self.assertContains(detail, "Finaliser le paiement")
        self.assertContains(detail, reverse("orders:confirmation", kwargs={"number": pending.number}))

    def test_tracking_reference_and_reorder(self):
        order = self.order(Order.Status.COMPLETED, quantity=2)
        Order.objects.filter(pk=order.pk).update(tracking_reference="GY-123")
        url = reverse("customer_portal:order_detail", kwargs={"number": order.number})
        self.assertContains(self.client.get(url), "GY-123")
        response = self.client.post(reverse("customer_portal:order_reorder", kwargs={"number": order.number}))
        self.assertRedirects(response, reverse("orders:cart"), fetch_redirect_response=False)
        self.assertEqual(self.client.session[Cart.session_key], {str(self.product.pk): 2})


class AddressTests(AccountTestCase):
    def post_address(self, **data):
        payload = {"label": "Maison", "recipient_name": "Awa", "phone": "", "address": "1 rue des Palmistes", "postal_code": "97300", "city": "Cayenne", **data}
        return self.client.post(reverse("customer_portal:address_create"), payload)

    def test_first_address_becomes_default_and_default_moves(self):
        self.assertRedirects(self.post_address(), reverse("customer_portal:addresses"))
        first = CustomerAddress.objects.get()
        self.assertTrue(first.is_default)
        self.post_address(label="Travail", is_default="on")
        first.refresh_from_db()
        self.assertFalse(first.is_default)
        self.client.post(reverse("customer_portal:address_default", kwargs={"pk": first.pk}))
        self.assertEqual(CustomerAddress.objects.get(is_default=True), first)
        self.client.post(reverse("customer_portal:address_delete", kwargs={"pk": first.pk}))
        self.assertTrue(CustomerAddress.objects.get().is_default)

    def test_addresses_belong_to_their_owner_and_are_limited(self):
        other = Customer.objects.create(full_name="Autre", email="autre@example.test")
        foreign = CustomerAddress.objects.create(customer=other, label="X", recipient_name="X", address="x", postal_code="1", city="x")
        self.assertEqual(self.client.post(reverse("customer_portal:address_delete", kwargs={"pk": foreign.pk})).status_code, 404)
        for index in range(CustomerAddress.MAX_PER_CUSTOMER):
            CustomerAddress.objects.create(customer=self.customer, label=f"A{index}", recipient_name="A", address="a", postal_code="1", city="a")
        self.assertRedirects(self.client.get(reverse("customer_portal:address_create")), reverse("customer_portal:addresses"))

    def test_checkout_is_prefilled_with_default_address_and_preferred_fulfillment(self):
        zone = DeliveryZone.objects.create(name="Île de Cayenne", communes="Cayenne", fee_cents=500)
        CustomerAddress.objects.create(customer=self.customer, label="Maison", recipient_name="Awa", address="1 rue des Palmistes", postal_code="97300", city="Cayenne", delivery_zone=zone, is_default=True)
        Customer.objects.filter(pk=self.customer.pk).update(preferred_fulfillment="DELIVERY")
        session = self.client.session
        session[Cart.session_key] = {str(self.product.pk): 1}
        session.save()
        form = self.client.get(reverse("orders:checkout")).context["form"]
        self.assertEqual(form.initial["fulfillment"], "DELIVERY")
        self.assertEqual(form.initial["shipping_address"], "1 rue des Palmistes")
        self.assertEqual(form.initial["delivery_zone"], zone.pk)


class ProfileTests(AccountTestCase):
    url = reverse("customer_portal:profile")

    def test_profile_update(self):
        self.client.post(self.url, {"action": "profile", "profile-full_name": "Awa Nouvelle", "profile-phone": "0694 00"})
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.full_name, "Awa Nouvelle")

    def test_email_change_needs_password_and_confirmation_link(self):
        response = self.client.post(self.url, {"action": "email", "email-email": "new@example.test", "email-password": "wrong"})
        self.assertContains(response, "Mot de passe incorrect")
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(self.url, {"action": "email", "email-email": "new@example.test", "email-password": PASSWORD})
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "awa@example.test")  # nothing changes before confirmation
        link = next(line for line in mail.outbox[-1].body.splitlines() if "/confirmer-e-mail/" in line).strip()
        with self.captureOnCommitCallbacks(execute=True):
            self.client.get(link)
        self.user.refresh_from_db()
        self.customer.refresh_from_db()
        self.assertEqual((self.user.email, self.customer.email), ("new@example.test", "new@example.test"))
        self.assertIn("awa@example.test", mail.outbox[-1].to)  # the old address is told

    def test_email_already_used_is_refused(self):
        User.objects.create_user("other", email="taken@example.test", password="x")
        response = self.client.post(self.url, {"action": "email", "email-email": "taken@example.test", "email-password": PASSWORD})
        self.assertContains(response, "déjà utilisée")

    def test_password_change_keeps_the_session_and_warns_by_email(self):
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(self.url, {"action": "password", "password-old_password": PASSWORD, "password-new_password1": "Nouveau-Motif-2027", "password-new_password2": "Nouveau-Motif-2027"})
        self.assertRedirects(response, self.url)
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self.assertIn("mot de passe", mail.outbox[-1].subject.lower())


class PreferencesAndDataTests(AccountTestCase):
    def test_marketing_consent_is_dated_and_withdrawn(self):
        url = reverse("customer_portal:preferences")
        self.client.post(url, {"preferred_fulfillment": "PICKUP", "marketing_opt_in": "on"})
        self.customer.refresh_from_db()
        self.assertTrue(self.customer.marketing_opt_in)
        self.assertIsNotNone(self.customer.marketing_opt_in_at)
        self.client.post(url, {"preferred_fulfillment": ""})
        self.customer.refresh_from_db()
        self.assertEqual((self.customer.marketing_opt_in, self.customer.marketing_opt_in_at, self.customer.preferred_fulfillment), (False, None, ""))

    def test_export_includes_addresses_and_preferences_and_erasure_removes_them(self):
        CustomerAddress.objects.create(customer=self.customer, label="Maison", recipient_name="Awa", address="1 rue", postal_code="97300", city="Cayenne")
        data = json.loads(self.client.get(reverse("customer_portal:privacy_export")).content)
        self.assertEqual(data["profiles"][0]["addresses"][0]["label"], "Maison")
        self.assertIn("marketing_opt_in", data["profiles"][0]["preferences"])
        response = self.client.post(reverse("customer_portal:privacy"), {"password": PASSWORD, "confirm": "on"})
        self.assertRedirects(response, reverse("home"), fetch_redirect_response=False)
        self.assertFalse(CustomerAddress.objects.exists())

    def test_deletion_form_hidden_while_an_order_is_open(self):
        self.order(Order.Status.PROCESSING)
        response = self.client.get(reverse("customer_portal:privacy"))
        self.assertContains(response, "Une commande est en cours")
        self.assertNotContains(response, "Supprimer définitivement")
