"""Management area: every screen renders, and the functions added with the redesign behave."""
import csv
import io
from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from billing.models import CreditNote, Invoice
from catalog.models import Collection, Product, ProductImage
from core.models import FaqEntry, SiteContent
from core.testing import TEST_STORAGES, make_product, make_staff
from inventory.models import StockItem
from orders.models import Customer, DeliveryZone, Order, OrderItem, PromoCode
from orders.services import create_web_order

User = get_user_model()


def paid_order(product=None, *, status=Order.Status.PAID, total=1800, channel=Order.Channel.WEB, customer=None, days_ago=0):
    order = Order.objects.create(
        channel=channel, status=status, subtotal_cents=total, total_cents=total, customer=customer,
        created_at=timezone.now() - timedelta(days=days_ago),
    )
    if product is not None:
        OrderItem.objects.create(order=order, product=product, product_name=product.name, sku=product.sku, quantity=2, unit_price_cents=total // 2)
    return order


def read_csv(response):
    content = response.content.decode("utf-8")
    assert content.startswith("﻿"), "Excel needs the UTF-8 byte order mark"
    return list(csv.reader(io.StringIO(content.lstrip("﻿")), delimiter=";"))


def png_upload(name="photo.png"):
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (8, 8), (183, 123, 97)).save(buffer, "PNG")
    return SimpleUploadedFile(name, buffer.getvalue(), content_type="image/png")


@override_settings(STORAGES=TEST_STORAGES)
class EveryScreenRendersTests(TestCase):
    """A superuser opens each management page: no error, and the shared layout is there."""

    @classmethod
    def setUpTestData(cls):
        call_command("setup_roles", stdout=io.StringIO())

    def setUp(self):
        self.admin = make_staff("admin", superuser=True)
        self.client.force_login(self.admin)
        self.product = make_product(name="Rose sauvage", on_hand=1, threshold=3)
        self.collection = Collection.objects.create(name="Floral", slug="floral")
        self.customer = Customer.objects.create(full_name="Awa Client", email="awa@example.test", phone="0694000000")
        self.order = paid_order(self.product, customer=self.customer)
        self.pos_order = paid_order(self.product, channel=Order.Channel.POS, status=Order.Status.COMPLETED)
        self.zone = DeliveryZone.objects.create(name="Cayenne", communes="Cayenne", fee_cents=500)
        self.promo = PromoCode.objects.create(code="bienvenue10", value=10)
        self.faq = FaqEntry.objects.create(question="Tenue à l'eau ?", answer="Oui.")
        self.invoice = Invoice.objects.create(order=self.order, buyer_name="Awa Client")
        # A till sale without customer and a delivery whose zone was deleted since must still render.
        Invoice.objects.create(order=self.pos_order)
        self.orphan_delivery = Order.objects.create(channel=Order.Channel.WEB, status=Order.Status.PAID, fulfillment=Order.Fulfillment.DELIVERY, total_cents=100)

    def test_all_pages_render(self):
        pages = [
            reverse("backoffice:dashboard"),
            reverse("backoffice:statistics"),
            reverse("backoffice:statistics") + "?periode=365",
            reverse("backoffice:orders"),
            reverse("backoffice:orders") + "?status=to_prepare&sort=-total&du=2026-01-01&au=2030-01-01",
            reverse("backoffice:order_detail", args=[self.order.number]),
            reverse("backoffice:order_detail", args=[self.orphan_delivery.number]),
            reverse("backoffice:packing_slip", args=[self.order.number]),
            reverse("backoffice:preparation"),
            reverse("backoffice:promotions"),
            reverse("backoffice:promotion_create"),
            reverse("backoffice:promotion_update", args=[self.promo.pk]),
            reverse("backoffice:products"),
            reverse("backoffice:products") + "?status=low&sort=-stock",
            reverse("backoffice:product_create"),
            reverse("backoffice:product_update", args=[self.product.pk]),
            reverse("backoffice:collections"),
            reverse("backoffice:collection_update", args=[self.collection.pk]),
            reverse("backoffice:customers") + "?sort=-value",
            reverse("backoffice:customer_detail", args=[self.customer.pk]),
            reverse("backoffice:settings"),
            reverse("backoffice:delivery_zones"),
            reverse("backoffice:delivery_zone_create"),
            reverse("backoffice:delivery_zone_update", args=[self.zone.pk]),
            reverse("backoffice:team"),
            reverse("backoffice:team_create"),
            reverse("backoffice:team_update", args=[self.admin.pk]),
            reverse("backoffice:content"),
            reverse("backoffice:faq_create"),
            reverse("backoffice:faq_update", args=[self.faq.pk]),
            reverse("backoffice:notifications"),
            reverse("billing:list"),
            reverse("billing:settings"),
            reverse("billing:detail", args=[self.invoice.pk]),
            reverse("inventory:list"),
            reverse("inventory:list") + "?low=1",
            reverse("pos:sale"),
            reverse("pos:receipt", args=[self.pos_order.number]),
        ]
        for url in pages:
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                if url != reverse("backoffice:packing_slip", args=[self.order.number]):
                    self.assertContains(response, 'class="bo-shell"')
                    self.assertContains(response, 'aria-current="page"')

    def test_dashboard_lists_low_stock_with_available_quantity(self):
        # Regression: the dashboard crashed when a product reached its alert threshold.
        response = self.client.get(reverse("backoffice:dashboard"))
        self.assertContains(response, "Rose sauvage")
        self.assertContains(response, "1 dispo.")

    def test_sidebar_counters_show_orders_to_prepare_and_low_stock(self):
        response = self.client.get(reverse("backoffice:products"))
        self.assertEqual(response.context["preparation_count"], 2)
        self.assertEqual(response.context["low_stock_count"], 1)

    def test_login_page_uses_management_layout(self):
        self.client.logout()
        response = self.client.get(reverse("backoffice:login"))
        self.assertContains(response, "bo-login")


@override_settings(STORAGES=TEST_STORAGES)
class RoleAccessTests(TestCase):
    """The roles created by ``setup_roles`` see what their job needs, nothing more."""

    @classmethod
    def setUpTestData(cls):
        call_command("setup_roles", stdout=io.StringIO())

    def member(self, role):
        user = make_staff()
        user.groups.add(Group.objects.get(name=role))
        self.client.force_login(user)
        return user

    def test_sales_operator_reaches_the_till_but_not_settings_or_team(self):
        self.member("Opérateurs de vente")
        self.assertEqual(self.client.get(reverse("backoffice:dashboard")).status_code, 200)
        self.assertEqual(self.client.get(reverse("pos:sale")).status_code, 200)
        response = self.client.get(reverse("backoffice:settings"))
        self.assertContains(response, "Aucun réglage accessible")
        for name in ("backoffice:team", "backoffice:promotions", "backoffice:content", "billing:export"):
            with self.subTest(name=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 302)

    def test_manager_handles_promotions_and_content_but_not_the_team(self):
        self.member("Gestionnaires")
        self.assertEqual(self.client.get(reverse("backoffice:promotions")).status_code, 200)
        self.assertEqual(self.client.get(reverse("backoffice:content")).status_code, 200)
        self.assertEqual(self.client.get(reverse("backoffice:team")).status_code, 302)


@override_settings(STORAGES=TEST_STORAGES)
class BulkActionTests(TestCase):
    def test_products_are_published_in_bulk_and_the_list_filters_are_kept(self):
        self.client.force_login(make_staff(None, "catalog.view_product", "catalog.change_product"))
        drafts = [make_product(status=Product.Status.DRAFT) for _ in range(2)]
        back = reverse("backoffice:products") + "?status=DRAFT"
        response = self.client.post(reverse("backoffice:product_bulk"), {
            "action": "publish", "selected": [p.pk for p in drafts], "next": back,
        })
        self.assertRedirects(response, back)
        self.assertEqual(Product.objects.filter(status=Product.Status.PUBLISHED).count(), 2)

    def test_bulk_product_action_requires_change_permission(self):
        self.client.force_login(make_staff(None, "catalog.view_product"))
        product = make_product(status=Product.Status.DRAFT)
        self.client.post(reverse("backoffice:product_bulk"), {"action": "publish", "selected": [product.pk]})
        product.refresh_from_db()
        self.assertEqual(product.status, Product.Status.DRAFT)

    def test_bulk_product_action_refuses_an_external_return_address(self):
        self.client.force_login(make_staff(None, "catalog.view_product", "catalog.change_product"))
        response = self.client.post(reverse("backoffice:product_bulk"), {
            "action": "archive", "selected": [make_product().pk], "next": "https://evil.example/",
        })
        self.assertRedirects(response, reverse("backoffice:products"), fetch_redirect_response=False)

    def test_orders_move_through_the_workflow_and_invalid_ones_are_skipped(self):
        self.client.force_login(make_staff(None, "orders.view_order", "orders.change_order"))
        to_prepare = paid_order()
        finished = paid_order(status=Order.Status.COMPLETED)
        response = self.client.post(reverse("backoffice:order_bulk"), {
            "action": "processing", "selected": [to_prepare.number, finished.number],
        }, follow=True)
        to_prepare.refresh_from_db()
        finished.refresh_from_db()
        self.assertEqual(to_prepare.status, Order.Status.PROCESSING)
        self.assertEqual(finished.status, Order.Status.COMPLETED)
        self.assertContains(response, finished.number)
        self.assertTrue(to_prepare.status_history.filter(actor__isnull=False).exists())


@override_settings(STORAGES=TEST_STORAGES)
class PreparationTests(TestCase):
    def setUp(self):
        self.client.force_login(make_staff(None, "orders.view_order", "orders.change_order"))

    def test_queue_groups_paid_orders_by_step_and_advances_them(self):
        paid = paid_order(make_product())
        ready = paid_order(status=Order.Status.READY)
        paid_order(status=Order.Status.COMPLETED)
        paid_order(status=Order.Status.PENDING)
        response = self.client.get(reverse("backoffice:preparation"))
        self.assertEqual(response.context["total"], 2)
        columns = {column["status"]: column["orders"] for column in response.context["columns"]}
        self.assertEqual(columns[Order.Status.PAID], [paid])
        self.assertEqual(columns[Order.Status.READY], [ready])

        queue = reverse("backoffice:preparation")
        response = self.client.post(reverse("backoffice:order_update", args=[paid.number]), {"status": Order.Status.PROCESSING, "next": queue})
        self.assertRedirects(response, queue)
        paid.refresh_from_db()
        self.assertEqual(paid.status, Order.Status.PROCESSING)

    def test_packing_slip_lists_items_to_pick(self):
        order = paid_order(make_product(name="Pivoine"))
        response = self.client.get(reverse("backoffice:packing_slip", args=[order.number]))
        self.assertContains(response, "Pivoine")
        self.assertEqual(response.context["item_count"], 2)


@override_settings(STORAGES=TEST_STORAGES)
class ExportTests(TestCase):
    def test_order_export_follows_the_list_filters(self):
        self.client.force_login(make_staff(None, "orders.view_order"))
        customer = Customer.objects.create(full_name="Inès Martin", email="ines@example.test")
        kept = paid_order(customer=customer, total=2450)
        paid_order(status=Order.Status.CANCELLED)
        response = self.client.get(reverse("backoffice:order_export") + "?status=PAID")
        self.assertEqual(response["Content-Type"], "text/csv; charset=utf-8")
        rows = read_csv(response)
        self.assertEqual(rows[0][0], "Numéro")
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1][0], kept.number)
        self.assertIn("Inès Martin", rows[1])
        self.assertEqual(rows[1][13], "24,50")

    def test_customer_export_counts_only_paid_orders(self):
        self.client.force_login(make_staff(None, "orders.view_customer"))
        customer = Customer.objects.create(full_name="Léa", email="lea@example.test")
        paid_order(customer=customer, total=1000)
        paid_order(customer=customer, total=5000, status=Order.Status.CANCELLED)
        rows = read_csv(self.client.get(reverse("backoffice:customer_export")))
        self.assertEqual(rows[1][0], "Léa")
        self.assertEqual(rows[1][7:], ["1", "10,00"])

    def test_accounting_export_uses_stored_amounts_and_signs_credit_notes(self):
        self.client.force_login(make_staff(None, "billing.view_invoice"))
        order = paid_order(total=1200)
        today = timezone.localdate()
        # Fixture amounts only: issuing goes through billing.services, the export just reads what was stored.
        invoice = Invoice.objects.create(order=order, buyer_name="Client")
        Invoice.objects.filter(pk=invoice.pk).update(
            number="F-2026-0001", status=Invoice.Status.ISSUED, issue_date=today,
            total_excl_tax_cents=1000, total_tax_cents=200, total_incl_tax_cents=1200,
            tax_breakdown=[{"rate": "20.000", "base_cents": 1000, "tax_cents": 200, "gross_cents": 1200}],
        )
        invoice.refresh_from_db()
        CreditNote.objects.create(
            invoice=invoice, number="A-2026-0001", amount_cents=600, reason="Retour",
            tax_breakdown=[{"rate": "20.000", "base_cents": 500, "tax_cents": 100, "gross_cents": 600}],
        )
        Invoice.objects.create(order=paid_order(), buyer_name="Brouillon")
        url = reverse("billing:export") + f"?du={today:%Y-%m-%d}&au={today:%Y-%m-%d}"
        rows = read_csv(self.client.get(url))
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[1][1:3] + rows[1][6:], ["Facture", "F-2026-0001", "20", "10,00", "2,00", "12,00"])
        self.assertEqual(rows[2][1:4] + rows[2][6:], ["Avoir", "A-2026-0001", "F-2026-0001", "20", "-5,00", "-1,00", "-6,00"])


@override_settings(STORAGES=TEST_STORAGES)
class StatisticsTests(TestCase):
    def test_revenue_counts_paid_orders_of_the_period_only(self):
        self.client.force_login(make_staff(None, "orders.view_order"))
        product = make_product(name="Lotus")
        first = paid_order(product, total=3000)
        first.items.update(unit_cost_cents=600)
        paid_order(product, total=1000, channel=Order.Channel.POS)
        paid_order(total=9999, status=Order.Status.CANCELLED)
        paid_order(total=9999, status=Order.Status.PENDING)
        paid_order(total=7777, days_ago=60)
        response = self.client.get(reverse("backoffice:statistics") + "?periode=30")
        self.assertEqual(response.context["revenue"], 4000)
        self.assertEqual(response.context["order_count"], 2)
        self.assertEqual(response.context["average_basket"], 2000)
        self.assertEqual(response.context["top_products"][0]["units"], 4)
        self.assertEqual({c["label"]: c["share"] for c in response.context["channels"]}, {"Boutique en ligne": 75, "Vente physique": 25})
        self.assertEqual(len(response.context["buckets"]), 30)
        self.assertEqual(response.context["margin"], {"amount": 1800, "rate": 60, "coverage": 75})


@override_settings(STORAGES=TEST_STORAGES)
class PromoCodeTests(TestCase):
    def test_form_converts_euros_and_percent_and_rejects_bad_values(self):
        self.client.force_login(make_staff(None, "orders.view_promocode", "orders.add_promocode"))
        url = reverse("backoffice:promotion_create")
        base = {"code": "noel5", "kind": "FIXED", "amount": "5.00", "minimum_euros": "20", "is_active": "on"}
        self.assertRedirects(self.client.post(url, base), reverse("backoffice:promotions"))
        promo = PromoCode.objects.get()
        self.assertEqual((promo.code, promo.value, promo.minimum_subtotal_cents), ("NOEL5", 500, 2000))

        response = self.client.post(url, {**base, "code": "NOEL5"})
        self.assertFormError(response.context["form"], "code", "Ce code existe déjà.")
        response = self.client.post(url, {**base, "code": "TROP", "kind": "PERCENT", "amount": "150"})
        self.assertFormError(response.context["form"], "amount", "Indique un pourcentage entier entre 1 et 100.")
        response = self.client.post(url, {**base, "code": "avec espace"})
        self.assertTrue(response.context["form"].errors["code"])

    def test_web_order_applies_the_code_and_respects_its_limits(self):
        product = make_product(price="20.00", on_hand=10)
        customer = Customer.objects.create(full_name="Client", email="c@example.test")
        promo = PromoCode.objects.create(code="DIX", kind=PromoCode.Kind.PERCENT, value=10, max_uses=1, minimum_subtotal_cents=3000)
        rows = [{"product": product, "quantity": 2}]
        order = create_web_order(customer, rows, Order.Fulfillment.PICKUP, promo_code=promo)
        self.assertEqual((order.subtotal_cents, order.discount_cents, order.total_cents), (4000, 400, 3600))
        self.assertEqual(order.promo_code_label, "DIX")
        with self.assertRaisesMessage(ValidationError, "pas valable"):
            create_web_order(customer, rows, Order.Fulfillment.PICKUP, promo_code=promo)
        promo.max_uses = None
        promo.save()
        with self.assertRaisesMessage(ValidationError, "dès 30,00 €"):
            create_web_order(customer, [{"product": product, "quantity": 1}], Order.Fulfillment.PICKUP, promo_code=promo)

    def test_states(self):
        now = timezone.now()
        self.assertEqual(PromoCode(code="A", value=5, is_active=False).state(now), "inactive")
        self.assertEqual(PromoCode(code="B", value=5, starts_at=now + timedelta(days=1)).state(now), "scheduled")
        self.assertEqual(PromoCode(code="C", value=5, ends_at=now - timedelta(days=1)).state(now), "expired")

    @override_settings(STRIPE_SECRET_KEY="sk_test_x")
    @mock.patch("stripe.checkout.Session.create")
    @mock.patch("stripe.Coupon.create", return_value={"id": "co_1"})
    def test_stripe_charges_the_discounted_total(self, coupon_create, session_create):
        from payments.services import create_checkout_session

        session_create.return_value = mock.Mock(id="cs_1", url="https://checkout.stripe.test/cs_1")
        product = make_product(price="20.00")
        promo = PromoCode.objects.create(code="CINQ", kind=PromoCode.Kind.FIXED, value=500)
        order = create_web_order(Customer.objects.create(full_name="C", email="c@example.test"), [{"product": product, "quantity": 1}], Order.Fulfillment.PICKUP, promo_code=promo)
        create_checkout_session(order, RequestFactory().get("/"))
        self.assertEqual(coupon_create.call_args.kwargs["amount_off"], 500)
        self.assertEqual(session_create.call_args.kwargs["discounts"], [{"coupon": "co_1"}])

    @override_settings(STRIPE_SECRET_KEY="sk_test_x")
    @mock.patch("stripe.checkout.Session.create")
    def test_stripe_session_without_discount_sends_no_coupon(self, session_create):
        from payments.services import create_checkout_session

        session_create.return_value = mock.Mock(id="cs_1", url="https://checkout.stripe.test/cs_1")
        order = create_web_order(Customer.objects.create(full_name="C", email="c@example.test"), [{"product": make_product(), "quantity": 1}], Order.Fulfillment.PICKUP)
        create_checkout_session(order, RequestFactory().get("/"))
        self.assertNotIn("discounts", session_create.call_args.kwargs)


@override_settings(STORAGES=TEST_STORAGES)
class ProductGalleryTests(TestCase):
    def test_several_photos_are_added_after_the_existing_ones(self):
        self.client.force_login(make_staff(None, "catalog.view_product", "catalog.change_product"))
        product = make_product()
        ProductImage.objects.create(product=product, image=png_upload("first.png"), display_order=4)
        data = {
            "name": product.name, "sku": product.sku, "price": "12.50", "status": product.status, "alert_threshold": "5",
            "gallery-TOTAL_FORMS": "1", "gallery-INITIAL_FORMS": "1", "gallery-MIN_NUM_FORMS": "0", "gallery-MAX_NUM_FORMS": "12",
            "gallery-0-id": product.images.get().pk, "gallery-0-alt_text": "Sur l'avant-bras", "gallery-0-display_order": "4",
            "upload-photos": [png_upload("a.png"), png_upload("b.png")],
        }
        response = self.client.post(reverse("backoffice:product_update", args=[product.pk]), data)
        self.assertRedirects(response, reverse("backoffice:product_update", args=[product.pk]))
        self.assertEqual(list(product.images.order_by("display_order").values_list("display_order", flat=True)), [4, 5, 6])
        self.assertEqual(product.images.get(display_order=4).alt_text, "Sur l'avant-bras")
        self.assertEqual(StockItem.objects.get(product=product).alert_threshold, 5)

    def test_a_non_image_upload_is_refused(self):
        self.client.force_login(make_staff(None, "catalog.view_product", "catalog.change_product"))
        product = make_product()
        data = {
            "name": product.name, "sku": product.sku, "price": "12.50", "status": product.status, "alert_threshold": "3",
            "gallery-TOTAL_FORMS": "0", "gallery-INITIAL_FORMS": "0", "gallery-MIN_NUM_FORMS": "0", "gallery-MAX_NUM_FORMS": "12",
            "upload-photos": [SimpleUploadedFile("x.png", b"not an image", content_type="image/png")],
        }
        response = self.client.post(reverse("backoffice:product_update", args=[product.pk]), data)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(product.images.exists())


@override_settings(STORAGES=TEST_STORAGES)
class TeamTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("setup_roles", stdout=io.StringIO())

    def setUp(self):
        self.admin = make_staff("chef")
        self.admin.groups.add(Group.objects.get(name="Administrateurs"))
        self.client.force_login(self.admin)

    def payload(self, **extra):
        return {
            "first_name": "Maya", "last_name": "Joseph", "username": "maya", "email": "Maya@Example.test",
            "role": Group.objects.get(name="Opérateurs de vente").pk, "is_active": "on",
            "password1": "Caisse-Weska-2026", "password2": "Caisse-Weska-2026", **extra,
        }

    def test_admin_creates_a_staff_account_with_one_role(self):
        response = self.client.post(reverse("backoffice:team_create"), self.payload())
        self.assertRedirects(response, reverse("backoffice:team"))
        member = User.objects.get(username="maya")
        self.assertTrue(member.is_staff)
        self.assertEqual(member.email, "maya@example.test")
        self.assertTrue(member.check_password("Caisse-Weska-2026"))
        self.assertEqual(list(member.groups.values_list("name", flat=True)), ["Opérateurs de vente"])

        manager = Group.objects.get(name="Gestionnaires").pk
        self.client.post(reverse("backoffice:team_update", args=[member.pk]), self.payload(role=manager, password1="", password2=""))
        member.refresh_from_db()
        self.assertEqual(list(member.groups.values_list("name", flat=True)), ["Gestionnaires"])
        self.assertTrue(member.check_password("Caisse-Weska-2026"))

    def test_weak_or_mismatched_passwords_are_refused(self):
        response = self.client.post(reverse("backoffice:team_create"), self.payload(password1="12345678", password2="12345678"))
        self.assertTrue(response.context["form"].errors["password1"])
        response = self.client.post(reverse("backoffice:team_create"), self.payload(password2="autre-chose-2026"))
        self.assertTrue(response.context["form"].errors["password2"])
        self.assertFalse(User.objects.filter(username="maya").exists())

    def test_admin_cannot_remove_their_own_access_or_role(self):
        payload = self.payload(username="chef", email="chef@example.test", password1="", password2="", is_active="")
        self.client.post(reverse("backoffice:team_update", args=[self.admin.pk]), payload)
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.is_active)
        self.assertTrue(self.admin.groups.filter(name="Administrateurs").exists())

    def test_the_last_administrator_cannot_be_demoted(self):
        from backoffice.forms import TeamMemberForm

        payload = self.payload(username="chef", email="chef@example.test", password1="", password2="")
        form = TeamMemberForm(payload, instance=self.admin)
        self.assertFalse(form.is_valid())
        self.assertIn("au moins un administrateur actif", str(form.non_field_errors()))

        other = make_staff("second")
        other.groups.add(Group.objects.get(name="Administrateurs"))
        self.assertTrue(TeamMemberForm(payload, instance=self.admin).is_valid())

    def test_non_superuser_cannot_edit_a_superuser(self):
        root = make_staff("root", superuser=True)
        self.assertEqual(self.client.get(reverse("backoffice:team_update", args=[root.pk])).status_code, 403)


@override_settings(STORAGES=TEST_STORAGES)
class ContentTests(TestCase):
    def setUp(self):
        self.client.force_login(make_staff(None, "core.view_faqentry", "core.add_faqentry", "core.change_faqentry", "core.delete_faqentry", "core.change_sitecontent"))

    def test_announcement_bar_is_edited_from_the_management_area(self):
        response = self.client.post(reverse("backoffice:content"), {"announcement_left": "Nouvelle collection en ligne", "announcement_right": ""})
        self.assertRedirects(response, reverse("backoffice:content"))
        self.assertEqual(SiteContent.load().announcement_left, "Nouvelle collection en ligne")
        self.assertContains(self.client.get(reverse("home")), "Nouvelle collection en ligne")

    def test_faq_entries_are_added_published_and_deleted(self):
        self.client.post(reverse("backoffice:faq_create"), {"question": "Peut-on se baigner ?", "answer": "Oui, après 2 heures.", "display_order": "1", "is_published": "on"})
        entry = FaqEntry.objects.get()
        self.assertContains(self.client.get(reverse("faq")), "Peut-on se baigner ?")
        self.client.post(reverse("backoffice:faq_update", args=[entry.pk]), {"question": entry.question, "answer": entry.answer, "display_order": "1"})
        self.assertNotContains(self.client.get(reverse("faq")), "Peut-on se baigner ?")
        self.client.post(reverse("backoffice:faq_delete", args=[entry.pk]))
        self.assertFalse(FaqEntry.objects.exists())


class ListFilterTests(TestCase):
    """Customers, promo codes and notifications can be narrowed down from their lists."""

    def setUp(self):
        self.admin = make_staff("filtres", superuser=True)
        self.client.force_login(self.admin)

    def test_customer_segments_and_filters(self):
        product = make_product(price="10.00", on_hand=50)
        loyal = Customer.objects.create(full_name="Awa Fidèle", email="awa@example.test", marketing_opt_in=True)
        once = Customer.objects.create(full_name="Léo Unique", email="leo@example.test", preferred_fulfillment="DELIVERY")
        Customer.objects.create(full_name="Zoé Curieuse", email="zoe@example.test")
        paid_order(product, customer=loyal)
        paid_order(product, customer=loyal)
        paid_order(product, customer=once)
        url = reverse("backoffice:customers")

        response = self.client.get(url, {"segment": "loyal"})
        self.assertContains(response, "Awa Fidèle")
        self.assertNotContains(response, "Léo Unique")
        self.assertEqual(dict((key, count) for key, _, count in response.context["segment_tabs"]), {"": 3, "loyal": 1, "once": 1, "none": 1, "new": 3})
        self.assertContains(self.client.get(url, {"segment": "none"}), "Zoé Curieuse")
        response = self.client.get(url, {"nouveautes": "yes"})
        self.assertEqual([c.full_name for c in response.context["customers"]], ["Awa Fidèle"])
        response = self.client.get(url, {"remise": "DELIVERY"})
        self.assertEqual([c.full_name for c in response.context["customers"]], ["Léo Unique"])
        response = self.client.get(url, {"compte": "account"})
        self.assertContains(response, "Aucun client ne correspond")

        rows = list(csv.reader(io.StringIO(self.client.get(reverse("backoffice:customer_export"), {"segment": "loyal"}).content.decode("utf-8-sig")), delimiter=";"))
        self.assertEqual([row[0] for row in rows[1:]], ["Awa Fidèle"])

    def test_promo_codes_by_state_and_search(self):
        PromoCode.objects.create(code="ETE10", value=10)
        PromoCode.objects.create(code="NOEL5", value=5, is_active=False)
        url = reverse("backoffice:promotions")
        response = self.client.get(url, {"etat": "inactive"})
        self.assertContains(response, "NOEL5")
        self.assertNotContains(response, "ETE10")
        response = self.client.get(url, {"q": "ete"})
        self.assertEqual([p.code for p in response.context["promos"]], ["ETE10"])

    def test_notifications_unread_and_by_type(self):
        from backoffice.models import Notification

        def notify(kind, read=False):
            return Notification.objects.create(
                audience=Notification.Audience.STAFF, recipient_user=self.admin, kind=kind, title=f"Titre {kind}", message="…", dedupe_key=f"test-{kind}",
                read_at=timezone.now() if read else None,
            )

        notify(Notification.Kind.LOW_STOCK)
        notify(Notification.Kind.ORDER_RECEIVED, read=True)
        url = reverse("backoffice:notifications")
        response = self.client.get(url, {"vue": "unread"})
        self.assertContains(response, "Titre LOW_STOCK")
        self.assertNotContains(response, "Titre ORDER_RECEIVED")
        response = self.client.get(url, {"type": "ORDER_RECEIVED"})
        self.assertEqual([n.kind for n in response.context["notifications"]], ["ORDER_RECEIVED"])
