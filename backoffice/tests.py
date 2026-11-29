from urllib.parse import urlparse

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse

from backoffice.models import Notification
from backoffice.notifications import notify_order_created, notify_order_status, notify_payment_confirmed
from orders.models import Customer, Order, OrderItem, OrderStatusHistory
from orders.services import transition_order


User = get_user_model()
TEST_STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}


@override_settings(STORAGES=TEST_STORAGES)
class BackofficeAccessTests(TestCase):
    def grant(self, user, *permissions):
        user.user_permissions.add(*[
            Permission.objects.get(
                content_type__app_label=app_label,
                codename=codename,
            )
            for app_label, codename in permissions
        ])

    def test_anonymous_dashboard_redirects_to_staff_login(self):
        response = self.client.get(reverse("backoffice:dashboard"))

        self.assertEqual(response.status_code, 302)
        self.assertEqual(urlparse(response["Location"]).path, reverse("backoffice:login"))

    def test_staff_can_sign_in_but_customer_account_cannot(self):
        staff = User.objects.create_user("team", password="test-password-123", is_staff=True)
        self.grant(staff, ("orders", "view_order"))
        response = self.client.post(reverse("backoffice:login"), {
            "username": "team",
            "password": "test-password-123",
        }, follow=True)

        self.assertRedirects(response, reverse("backoffice:dashboard"), target_status_code=200)
        self.assertContains(response, "Vue d'ensemble")
        self.client.logout()

        User.objects.create_user("customer", password="test-password-123", is_staff=False)
        response = self.client.post(reverse("backoffice:login"), {
            "username": "customer",
            "password": "test-password-123",
        })

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].non_field_errors())


@override_settings(STORAGES=TEST_STORAGES)
class BackofficeOrderTests(TestCase):
    def setUp(self):
        self.staff = User.objects.create_user("manager", password="test-password-123", is_staff=True)
        self.staff.user_permissions.add(*[
            Permission.objects.get(content_type__app_label="orders", codename=codename)
            for codename in ("view_order", "change_order")
        ])
        self.client.force_login(self.staff)
        self.order = Order.objects.create(
            channel=Order.Channel.WEB,
            status=Order.Status.PAID,
            subtotal_cents=1800,
            total_cents=1800,
        )

    def test_order_list_renders_orders(self):
        response = self.client.get(reverse("backoffice:orders"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.order.number)

    def test_order_detail_renders_and_records_allowed_status_transition(self):
        detail_url = reverse("backoffice:order_detail", kwargs={"number": self.order.number})
        response = self.client.get(detail_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.order.number)

        response = self.client.post(detail_url, {
            "action": "status",
            "status": Order.Status.PROCESSING,
            "note": "Préparation commencée",
        })

        self.assertRedirects(response, detail_url)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, Order.Status.PROCESSING)
        self.assertTrue(OrderStatusHistory.objects.filter(
            order=self.order,
            old_status=Order.Status.PAID,
            new_status=Order.Status.PROCESSING,
            note="Préparation commencée",
            actor=self.staff,
        ).exists())

    def test_invalid_order_status_does_not_change_order(self):
        detail_url = reverse("backoffice:order_detail", kwargs={"number": self.order.number})

        response = self.client.post(detail_url, {
            "action": "status",
            "status": Order.Status.CANCELLED,
            "note": "Transition non disponible",
        })

        self.assertEqual(response.status_code, 200)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, Order.Status.PAID)

    def test_order_operations_save_tracking_and_internal_notes(self):
        detail_url = reverse("backoffice:order_detail", kwargs={"number": self.order.number})

        response = self.client.post(detail_url, {
            "action": "operations",
            "tracking_reference": "COLIS-123",
            "notes": "Prévenir le client avant le retrait.",
        })

        self.assertRedirects(response, detail_url)
        self.order.refresh_from_db()
        self.assertEqual(self.order.tracking_reference, "COLIS-123")
        self.assertEqual(self.order.notes, "Prévenir le client avant le retrait.")


@override_settings(STORAGES=TEST_STORAGES)
class BackofficeCustomerTests(TestCase):
    def test_customer_detail_updates_contact_without_changing_linked_login_email(self):
        staff = User.objects.create_user("customer-manager", password="test-password-123", is_staff=True)
        staff.user_permissions.add(*[
            Permission.objects.get(content_type__app_label="orders", codename=codename)
            for codename in ("view_customer", "change_customer")
        ])
        account = User.objects.create_user("client-account", email="client@example.com", password="test-password-123")
        customer = Customer.objects.create(
            user=account,
            full_name="Camille Client",
            email="client@example.com",
            phone="0694000000",
        )
        self.client.force_login(staff)
        detail_url = reverse("backoffice:customer_detail", kwargs={"pk": customer.pk})

        response = self.client.get(detail_url)
        self.assertEqual(response.status_code, 200)
        response = self.client.post(detail_url, {
            "full_name": "Camille Martin",
            "email": "new-address@example.com",
            "phone": "0694111111",
        })

        self.assertRedirects(response, detail_url)
        customer.refresh_from_db()
        account.refresh_from_db()
        self.assertEqual(customer.full_name, "Camille Martin")
        self.assertEqual(customer.phone, "0694111111")
        self.assertEqual(customer.email, "client@example.com")
        self.assertEqual(account.email, "client@example.com")


@override_settings(
    STORAGES=TEST_STORAGES,
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    WESKA_SITE_URL="https://shop.example.test",
    WESKA_ADMIN_EMAILS=[],
)
class NotificationFlowTests(TestCase):
    def setUp(self):
        self.staff = User.objects.create_user("notifier", email="team@example.test", password="test-password-123", is_staff=True)
        self.staff.user_permissions.add(Permission.objects.get(content_type__app_label="orders", codename="view_order"))
        self.customer_user = User.objects.create_user("notification-customer", email="client@example.test", password="test-password-123")
        self.customer = Customer.objects.create(
            user=self.customer_user,
            full_name="Camille Client",
            email="client@example.test",
        )
        self.order = Order.objects.create(
            customer=self.customer,
            channel=Order.Channel.WEB,
            status=Order.Status.PENDING,
            subtotal_cents=2500,
            total_cents=2500,
        )
        OrderItem.objects.create(
            order=self.order,
            product_name="Tatouage temporaire",
            sku="WI-TEST-01",
            quantity=2,
            unit_price_cents=1250,
        )

    def test_new_order_notifies_admin_and_customer_once_with_order_lines(self):
        with self.captureOnCommitCallbacks(execute=True):
            notify_order_created(self.order)
            notify_order_created(self.order)

        self.assertEqual(Notification.objects.filter(order=self.order).count(), 2)
        self.assertEqual(Notification.objects.filter(order=self.order, audience=Notification.Audience.STAFF).count(), 1)
        self.assertEqual(Notification.objects.filter(order=self.order, audience=Notification.Audience.CUSTOMER).count(), 1)
        self.assertEqual(len(mail.outbox), 2)
        self.assertTrue(all("Tatouage temporaire" in message.body for message in mail.outbox))
        self.assertTrue(all("shop.example.test" in message.body for message in mail.outbox))

    def test_payment_and_status_updates_reach_both_inboxes(self):
        self.order.status = Order.Status.PAID
        self.order.save(update_fields=["status"])

        with self.captureOnCommitCallbacks(execute=True):
            notify_payment_confirmed(self.order, event_key="stripe:test-event")
            transition_order(self.order, Order.Status.PROCESSING, self.staff, "Préparation commencée")

        self.assertEqual(Notification.objects.filter(order=self.order, audience=Notification.Audience.STAFF).count(), 2)
        self.assertEqual(Notification.objects.filter(order=self.order, audience=Notification.Audience.CUSTOMER).count(), 2)
        self.assertEqual(len(mail.outbox), 3)
        self.assertTrue(any("Paiement confirmé" in message.subject for message in mail.outbox))
        self.assertTrue(any("préparation" in message.subject.lower() for message in mail.outbox))

    def test_customer_can_read_and_mark_only_their_notifications(self):
        with self.captureOnCommitCallbacks(execute=True):
            notify_order_created(self.order)
        self.client.force_login(self.customer_user)
        inbox_url = reverse("customer_portal:notifications")

        response = self.client.get(inbox_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.order.number)
        notice = Notification.objects.get(audience=Notification.Audience.CUSTOMER, order=self.order)
        response = self.client.post(inbox_url, {"action": "read", "notification": notice.pk})

        self.assertRedirects(response, inbox_url)
        notice.refresh_from_db()
        self.assertIsNotNone(notice.read_at)
