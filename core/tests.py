from datetime import timedelta
from io import StringIO
from unittest import mock

from django.core import mail
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from backoffice.models import Notification
from backoffice.notifications import MAX_EMAIL_ATTEMPTS, deliver_notification_email, notify_order_created
from core.jobs import job_health, registered_jobs, run_due_jobs, run_job
from core.models import ContactMessage, ScheduledJobRun
from core.testing import TEST_STORAGES, make_product, make_staff
from inventory.models import StockReservation
from orders.models import Customer, Order
from orders.services import create_web_order


@override_settings(STORAGES=TEST_STORAGES, EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class SchedulerTests(TestCase):
    def test_once_runs_due_jobs_and_records_them(self):
        out = StringIO()
        call_command("run_scheduler", "--once", stdout=out)
        self.assertIn("expire_reservations : ok", out.getvalue())
        run = ScheduledJobRun.objects.get(name="expire_reservations")
        self.assertIsNotNone(run.last_success_at)
        self.assertEqual(run.run_count, 1)
        # Not due again right away: a second scheduler cannot run it twice.
        self.assertTrue(all(result is None for result in run_due_jobs().values()))
        self.assertTrue(all(run_due_jobs(force=True).values()))

    def test_scheduler_releases_expired_reservations(self):
        product = make_product(on_hand=2)
        customer = Customer.objects.create(full_name="C", email="c@example.test")
        order = create_web_order(customer, [{"product": product, "quantity": 2}], Order.Fulfillment.PICKUP)
        StockReservation.objects.update(expires_at=timezone.now() - timedelta(minutes=1))
        run_due_jobs()
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.CANCELLED)

    def test_failures_are_recorded_and_alerted_after_three(self):
        make_staff("ops", "orders.change_order")
        job = registered_jobs()[0]
        broken = type(job)(job.name, job.interval_seconds, mock.Mock(side_effect=RuntimeError("boom")), job.description)
        for _ in range(3):
            self.assertFalse(run_job(broken, force=True))
        run = ScheduledJobRun.objects.get(name=job.name)
        self.assertEqual(run.consecutive_failures, 3)
        self.assertIn("boom", run.last_error)
        self.assertTrue(Notification.objects.filter(kind=Notification.Kind.OPERATIONS_ALERT).exists())

    def test_job_health_flags_stale_jobs(self):
        self.assertTrue(all(job["stale"] for job in job_health().values()))
        run_due_jobs()
        self.assertFalse(any(job["stale"] for job in job_health().values()))
        later = timezone.now() + timedelta(days=4)
        self.assertTrue(all(job["stale"] for job in job_health(now=later).values()))


@override_settings(STORAGES=TEST_STORAGES, EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend", WESKA_ADMIN_EMAILS=[])
class EmailDeliveryModeTests(TestCase):
    def setUp(self):
        customer = Customer.objects.create(full_name="C", email="client@example.test")
        self.order = Order.objects.create(customer=customer, channel=Order.Channel.WEB, total_cents=100)

    @override_settings(WESKA_EMAIL_DELIVERY="worker")
    def test_worker_mode_defers_sending_to_scheduler(self):
        with self.captureOnCommitCallbacks(execute=True):
            notify_order_created(self.order)
        self.assertEqual(len(mail.outbox), 0)
        run_due_jobs()
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(Notification.objects.get(audience=Notification.Audience.CUSTOMER).email_status, Notification.EmailStatus.SENT)

    def test_exhausted_email_alerts_team_in_app(self):
        make_staff("ops", "orders.change_order", email="ops@example.test")
        with override_settings(WESKA_EMAIL_DELIVERY="worker"):
            notify_order_created(self.order)
        notice = Notification.objects.get(audience=Notification.Audience.CUSTOMER)
        with mock.patch("backoffice.notifications.InlineSiteVisualEmail.send", side_effect=OSError("smtp down")):
            for _ in range(MAX_EMAIL_ATTEMPTS + 1):
                deliver_notification_email(notice.pk)
        notice.refresh_from_db()
        self.assertEqual((notice.email_status, notice.email_attempts), (Notification.EmailStatus.FAILED, MAX_EMAIL_ATTEMPTS))
        alert = Notification.objects.get(kind=Notification.Kind.OPERATIONS_ALERT)
        self.assertEqual(alert.recipient_email, "")
        self.assertIn("client@example.test", alert.message)

    def test_retry_command(self):
        out = StringIO()
        call_command("retry_notification_emails", stdout=out)
        self.assertIn("e-mail(s) envoyé(s)", out.getvalue())


@override_settings(STORAGES=TEST_STORAGES, WESKA_HEALTH_TOKEN="secret-token")
class HealthAndRobotsTests(TestCase):
    def test_public_health_is_minimal(self):
        response = self.client.get(reverse("health"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(response.json()), {"status"})
        self.assertEqual(response.json()["status"], "degraded")  # jobs never ran
        self.assertEqual(self.client.get(reverse("health") + "?strict=1").status_code, 503)

    def test_token_gives_details_and_ok_after_jobs_ran(self):
        run_due_jobs()
        response = self.client.get(reverse("health") + "?strict=1", HTTP_X_HEALTH_TOKEN="secret-token")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["status"], "ok")
        self.assertIn("expire_reservations", body["jobs"])
        self.assertEqual(body["backlog"]["payment_events_unprocessed"], 0)
        self.assertNotIn("jobs", self.client.get(reverse("health"), HTTP_X_HEALTH_TOKEN="wrong").json())

    def test_database_down_answers_503(self):
        with mock.patch("core.views.connection.cursor", side_effect=Exception("down")):
            self.assertEqual(self.client.get(reverse("health")).status_code, 503)

    def test_robots_declares_sitemap_and_hides_private_areas(self):
        body = self.client.get(reverse("robots")).content.decode()
        self.assertIn("Sitemap: http://testserver/sitemap.xml", body)
        self.assertIn("Disallow: /gestion/", body)


class SiteIconTests(TestCase):
    def test_pages_declare_every_icon(self):
        for url in (reverse("home"), reverse("backoffice:login")):
            html = self.client.get(url).content.decode()
            for needle in ("favicon.ico", "favicon.svg", 'rel="apple-touch-icon"', 'rel="manifest" href="/site.webmanifest"'):
                self.assertIn(needle, html, msg=f"{url}: {needle}")

    def test_manifest_lists_existing_icons(self):
        from django.contrib.staticfiles import finders

        response = self.client.get(reverse("web_manifest"))
        self.assertEqual(response["Content-Type"], "application/manifest+json")
        manifest = response.json()
        self.assertEqual(manifest["name"], "WESKA INK")
        self.assertEqual({icon.get("purpose", "any") for icon in manifest["icons"]}, {"any", "maskable"})
        for icon in manifest["icons"]:
            name = icon["src"].removeprefix("/static/").split("?")[0]
            self.assertTrue(finders.find(name), icon["src"])

    def test_root_favicon_redirects_to_static_file(self):
        response = self.client.get("/favicon.ico")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/static/images/favicon.ico", response["Location"])


class JsonLogFormatTests(TestCase):
    def test_json_formatter_emits_one_object_per_line(self):
        import json
        import logging

        from core.logging import JsonFormatter

        record = logging.LogRecord("weska", logging.ERROR, __file__, 1, "Paiement %s", ("refusé",), None)
        payload = json.loads(JsonFormatter().format(record))
        self.assertEqual((payload["level"], payload["message"]), ("ERROR", "Paiement refusé"))


@override_settings(STORAGES=TEST_STORAGES, WESKA_MONITOR_BACKUPS=True, WESKA_HEALTH_TOKEN="t")
class ExternalBackupMonitoringTests(TestCase):
    def setUp(self):
        make_staff("ops", "orders.change_order")

    def health(self):
        return self.client.get(reverse("health"), HTTP_X_HEALTH_TOKEN="t").json()

    def test_backup_is_monitored_but_never_run_here(self):
        results = run_due_jobs(force=True)
        self.assertNotIn("backup", results)
        self.assertTrue(self.health()["jobs"]["backup"]["stale"])

    def test_backup_failure_degrades_health_and_alerts_once_per_run(self):
        now = timezone.now()
        ScheduledJobRun.objects.create(name="backup", last_success_at=now, consecutive_failures=1, run_count=4, last_error="S3")
        run_due_jobs()
        run_due_jobs(force=True)
        self.assertEqual(Notification.objects.filter(kind=Notification.Kind.OPERATIONS_ALERT, title__contains="backup").count(), 1)
        body = self.health()
        self.assertEqual(body["status"], "degraded")
        self.assertTrue(body["jobs"]["backup"]["failing"])

    def test_stale_backup_alerts(self):
        ScheduledJobRun.objects.create(name="backup", last_success_at=timezone.now() - timedelta(days=5), run_count=3)
        run_due_jobs()
        self.assertTrue(Notification.objects.filter(title__contains="en retard").exists())


@override_settings(STORAGES=TEST_STORAGES, STRIPE_SECRET_KEY="")
class HomePageTests(TestCase):
    def test_home_shows_real_catalogue_data(self):
        from catalog.models import Collection

        collection = Collection.objects.create(name="Botanique", slug="botanique", description="Fleurs et fougères.")
        featured = make_product(name="Rose sauvage", price="18.00")
        featured.collection = collection
        featured.is_featured = True
        featured.save()
        make_product(name="Lune libre", price="14.00")
        make_product(name="Brouillon", status="DRAFT")

        response = self.client.get(reverse("home"))

        # The intro showcases real published products only, the featured one first.
        self.assertEqual(response.context["hero_products"][0], featured)
        self.assertNotIn("Brouillon", [product.name for product in response.context["hero_products"]])
        self.assertEqual(response.context["products"][0], featured)
        self.assertContains(response, "Dès <strong>14,00")
        self.assertContains(response, "Tout le catalogue (2)")
        self.assertContains(response, "1 motif")
        self.assertNotContains(response, "Brouillon")
        # No photo yet: an honest placeholder, never a drawing presented as the product.
        self.assertContains(response, "Visuel à venir")
        self.assertNotContains(response, "images/flash-")
        # Without delivery zones nor Stripe, the page does not promise them.
        self.assertNotContains(response, "Livraison en Guyane")
        self.assertNotContains(response, "sécurisé</strong> par carte")

    @override_settings(STRIPE_SECRET_KEY="sk_test_x")
    def test_home_lists_delivery_communes_and_card_payment(self):
        from orders.models import DeliveryZone

        DeliveryZone.objects.create(name="Île de Cayenne", communes="Cayenne, Matoury", fee_cents=500)
        response = self.client.get(reverse("home"))
        self.assertContains(response, "Cayenne, Matoury")
        self.assertContains(response, "sécurisé</strong> par carte")

    def test_home_without_products(self):
        response = self.client.get(reverse("home"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Les premiers motifs arrivent bientôt.")
        self.assertNotContains(response, "Ajouter un produit")


@override_settings(STORAGES=TEST_STORAGES, DEBUG=False)
class ErrorPageTests(TestCase):
    def test_custom_404(self):
        response = self.client.get("/cette-page-n-existe-pas/")
        self.assertEqual(response.status_code, 404)
        self.assertContains(response, "Cette page n'existe pas.", status_code=404, html=False)


class InterfaceComponentTests(TestCase):
    def test_icon_tag_uses_the_vendored_sprite(self):
        from django.template import Context, Template

        html = Template('{% load icons %}{% icon "shopping-bag" %}').render(Context())
        self.assertIn('aria-hidden="true"', html)
        self.assertIn("vendor/lucide/sprite.svg#shopping-bag", html)

    @override_settings(DEBUG=True)
    def test_unknown_icon_fails_loudly_in_debug(self):
        from django.template import Context, Template, TemplateSyntaxError

        with self.assertRaises(TemplateSyntaxError):
            Template('{% load icons %}{% icon "does-not-exist" %}').render(Context())

    def test_storefront_forms_share_the_glass_field_markup(self):
        for name in ("contact", "customer_portal:login", "customer_portal:signup"):
            response = self.client.get(reverse(name))
            self.assertContains(response, 'class="glass-panel', msg_prefix=name)
            self.assertContains(response, 'class="form-control"', msg_prefix=name)

    def test_contact_errors_are_rendered_next_to_fields(self):
        response = self.client.post(reverse("contact"), {"full_name": "", "email": "x"})
        self.assertContains(response, 'class="form-field form-field-text has-error"')
        self.assertContains(response, 'class="form-error"')

    def test_contact_subject_is_chosen_from_a_list(self):
        page = self.client.get(reverse("contact") + "?sujet=commande").content.decode()
        self.assertIn('<option value="commande" selected>Suivi de ma commande</option>', page)
        self.assertIn('<option value="autre">Autre</option>', page)

        data = {"full_name": "Awa", "email": "awa@example.test", "subject": "retour", "message": "Bonjour"}
        self.assertEqual(self.client.post(reverse("contact"), data).status_code, 302)
        self.assertEqual(ContactMessage.objects.get().subject_label, "Annulation ou remboursement")

    def test_contact_other_subject_must_be_described(self):
        data = {"full_name": "Awa", "email": "awa@example.test", "subject": "autre", "message": "Bonjour"}
        response = self.client.post(reverse("contact"), data)
        self.assertContains(response, "Indique en quelques mots le sujet de ton message.")
        self.client.post(reverse("contact"), {**data, "subject_other": "  Atelier   en boutique "})
        self.assertEqual(ContactMessage.objects.get().subject_label, "Atelier en boutique")

    def test_empty_cart_badge_is_hidden(self):
        response = self.client.get(reverse("home"))
        self.assertContains(response, 'class="cart-button"')
        self.assertContains(response, "data-cart-count hidden>0</b>")


@override_settings(WESKA_SITE_URL="https://weska.example")
class SeoTests(TestCase):
    def _jsonld(self, response):
        import json
        import re

        blocks = re.findall(r'<script type="application/ld\+json">(.*?)</script>', response.content.decode(), re.S)
        return [json.loads(block) for block in blocks]

    def test_product_page_publishes_product_and_breadcrumb_data(self):
        product = make_product(name="Rose sauvage", price="18.00")
        response = self.client.get(product.get_absolute_url())
        types = {block["@type"]: block for block in self._jsonld(response)}
        self.assertEqual(types["Product"]["offers"]["price"], "18.00")
        self.assertEqual(types["Product"]["offers"]["priceCurrency"], "EUR")
        self.assertEqual(types["Product"]["offers"]["availability"], "https://schema.org/InStock")
        self.assertEqual(types["BreadcrumbList"]["itemListElement"][-1]["name"], "Rose sauvage")
        self.assertContains(response, f'<link rel="canonical" href="https://weska.example{product.get_absolute_url()}">')
        self.assertContains(response, '<meta property="og:type" content="product">')
        self.assertNotContains(response, 'name="robots"')

    def test_home_publishes_store_and_search_action(self):
        types = {block["@type"] for block in self._jsonld(self.client.get(reverse("home")))}
        self.assertEqual(types, {"OnlineStore", "WebSite"})

    def test_filtered_catalogue_is_canonicalised_to_the_plain_url(self):
        response = self.client.get(reverse("catalog:list"), {"q": "rose", "tri": "prix"})
        self.assertContains(response, '<link rel="canonical" href="https://weska.example/boutique/">')

    def test_private_pages_are_not_indexed(self):
        for name in ("orders:cart", "customer_portal:login"):
            self.assertContains(self.client.get(reverse(name)), '<meta name="robots" content="noindex, nofollow">', msg_prefix=name)

    def test_sitemap_lists_static_pages(self):
        response = self.client.get(reverse("sitemap"))
        for path in ("/boutique/", "/faq/", "/contact/"):
            self.assertContains(response, path)


class ProductionStaticFilesTests(TestCase):
    """The hashed storage used in production, against a real collectstatic run."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        import tempfile

        cls._static_root = tempfile.TemporaryDirectory()
        cls._settings = override_settings(
            STATIC_ROOT=cls._static_root.name,
            STORAGES={**TEST_STORAGES, "staticfiles": {"BACKEND": "core.storage.StaticFilesStorage"}},
        )
        cls._settings.enable()
        call_command("collectstatic", interactive=False, verbosity=0)

    @classmethod
    def tearDownClass(cls):
        cls._settings.disable()
        cls._static_root.cleanup()
        super().tearDownClass()

    def test_folder_gets_its_plain_url_and_files_stay_hashed(self):
        from django.templatetags.static import static

        self.assertEqual(static("vendor/bootswatch"), "/static/vendor/bootswatch")
        self.assertRegex(static("css/backoffice.css"), r"^/static/css/backoffice\.[0-9a-f]{12}\.css$")
        with self.assertRaisesMessage(ValueError, "Missing staticfiles manifest entry"):
            static("css/does-not-exist.css")

    def test_technical_admin_renders(self):
        from django.contrib.auth import get_user_model

        admin_user = get_user_model().objects.create_superuser("root", "root@example.com", "x-strong-password-1")
        self.client.force_login(admin_user)
        response = self.client.get("/gestion-technique/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-theme-base="/static/vendor/bootswatch"')


@override_settings(STORAGES=TEST_STORAGES, WESKA_HEALTH_TOKEN="secret-token")
class EmailBacklogTests(TestCase):
    def test_old_unsent_emails_degrade_health_and_show_the_smtp_error(self):
        from django.contrib.auth import get_user_model

        from core.models import OutgoingEmail

        run_due_jobs()
        email = OutgoingEmail.objects.create(subject="Vérifiez votre adresse", from_email="a@example.com", to=["client@example.com"],
                                             body="lien secret https://example.com/v/abc", status=OutgoingEmail.Status.FAILED,
                                             attempts=2, last_error="(535, b'Authentication failed')")
        body = self.client.get(reverse("health"), HTTP_X_HEALTH_TOKEN="secret-token").json()
        self.assertEqual(body["backlog"]["emails_not_sent"], 0)  # still fresh: the worker has time

        OutgoingEmail.objects.filter(pk=email.pk).update(created_at=timezone.now() - timedelta(minutes=20))
        body = self.client.get(reverse("health"), HTTP_X_HEALTH_TOKEN="secret-token").json()
        self.assertEqual(body["status"], "degraded")
        self.assertEqual(body["backlog"]["emails_not_sent"], 1)

        admin_user = get_user_model().objects.create_superuser("root", "root@example.com", "x-strong-password-1")
        self.client.force_login(admin_user)
        page = self.client.get(reverse("admin:core_outgoingemail_change", args=[email.pk]))
        self.assertContains(page, "Authentication failed")
        self.assertNotContains(page, "lien secret")
