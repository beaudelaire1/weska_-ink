"""End-to-end checks in a real browser (Playwright + Chromium).

They cover what unit tests cannot see: JavaScript and CSS actually loaded and working.
Run with ``python manage.py test core.tests_e2e``. Without Playwright or its browser
(``python -m playwright install chromium``) they are skipped, not failed.
"""
import os
import re
import unittest

from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import override_settings

from catalog.models import Collection
from core.testing import TEST_STORAGES, make_product

try:
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import expect, sync_playwright
except ImportError:  # pragma: no cover - optional dev dependency
    sync_playwright = None


@unittest.skipIf(sync_playwright is None, "Playwright n'est pas installé")
@override_settings(STORAGES=TEST_STORAGES)
class BrowserTests(StaticLiveServerTestCase):
    @classmethod
    def setUpClass(cls):
        # Playwright's sync API runs an event loop; Django's ORM is only used outside of it.
        os.environ.setdefault("DJANGO_ALLOW_ASYNC_UNSAFE", "true")
        super().setUpClass()
        cls.playwright = sync_playwright().start()
        try:
            cls.browser = cls.playwright.chromium.launch()
        except PlaywrightError as error:  # pragma: no cover - browser not installed
            cls.playwright.stop()
            super().tearDownClass()
            raise unittest.SkipTest(f"Chromium indisponible : {error}") from error

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()
        super().tearDownClass()

    def setUp(self):
        self.collection = Collection.objects.create(name="Botanique", slug="botanique", description="Fleurs.")
        self.product = make_product(name="Rose sauvage", price="18.00")
        self.product.collection = self.collection
        self.product.save()

    def page(self, **options):
        context = self.browser.new_context(**options)
        self.addCleanup(context.close)
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        self.addCleanup(lambda: self.assertEqual(errors, [], "Erreurs JavaScript dans la page"))
        return page

    def test_boutique_submenu_opens_with_mouse_and_keyboard(self):
        page = self.page(viewport={"width": 1440, "height": 900})
        page.goto(self.live_server_url + "/")
        menu = page.locator("#menu-collections")
        toggle = page.get_by_role("button", name="Afficher les collections")
        expect(menu).to_be_hidden()

        page.locator(".has-menu .primary-nav-link").hover()
        expect(menu).to_be_visible()
        expect(menu.get_by_role("link", name="Botanique")).to_be_visible()

        page.mouse.move(5, 600)
        expect(menu).to_be_hidden()

        toggle.focus()
        page.keyboard.press("Enter")
        expect(toggle).to_have_attribute("aria-expanded", "true")
        expect(menu).to_be_visible()
        page.keyboard.press("Escape")
        expect(menu).to_be_hidden()
        expect(toggle).to_be_focused()

        toggle.click()
        menu.get_by_role("link", name="Botanique").click()
        expect(page).to_have_url(self.live_server_url + self.collection.get_absolute_url())
        expect(page.locator("h1")).to_have_text("Botanique")

    def test_mobile_menu_and_submenu(self):
        page = self.page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        page.goto(self.live_server_url + "/")
        nav = page.locator("#navigation")
        expect(nav).to_be_hidden()
        page.get_by_role("button", name="Ouvrir le menu").click()
        expect(nav).to_be_visible()
        page.get_by_role("button", name="Afficher les collections").click()
        nav.get_by_role("link", name="Botanique").click()
        expect(page).to_have_url(self.live_server_url + self.collection.get_absolute_url())

    def test_quick_add_updates_the_cart_badge(self):
        page = self.page(viewport={"width": 1440, "height": 900})
        page.goto(self.live_server_url + "/boutique/")
        badge = page.locator("[data-cart-count]")
        expect(badge).to_be_hidden()
        page.get_by_role("button", name="Ajouter « Rose sauvage » au panier").click()
        expect(page.get_by_role("dialog")).to_be_visible()
        expect(page.locator("[data-cart-count]")).to_have_text("1")

    def test_hero_badge_never_covers_the_cards(self):
        # Le badge « N motifs disponibles » recouvrait la carte centrale sur téléphone.
        for index in range(2):
            make_product(name=f"Motif {index}")
        overlap = """() => {
            const badge = document.querySelector('.hero-badge').getBoundingClientRect();
            return [...document.querySelectorAll('.hero-card')].map(card => {
                const box = card.getBoundingClientRect();
                const width = Math.min(badge.right, box.right) - Math.max(badge.left, box.left);
                const height = Math.min(badge.bottom, box.bottom) - Math.max(badge.top, box.top);
                return Math.max(0, width) * Math.max(0, height);
            });
        }"""
        for width in (320, 390, 412, 768):
            with self.subTest(width=width):
                page = self.page(viewport={"width": width, "height": 900}, reduced_motion="reduce")
                page.goto(self.live_server_url + "/")
                self.assertEqual(page.locator(".hero-card").count(), 3)
                self.assertEqual(page.evaluate(overlap), [0, 0, 0])

    def test_product_cards_appear_on_scroll_and_stay_visible_without_motion(self):
        for index in range(12):
            make_product(name=f"Motif {index}")
        page = self.page(viewport={"width": 1440, "height": 900})
        page.goto(self.live_server_url + "/boutique/")
        last = page.locator(".pcard").last
        expect(last).not_to_have_class(re.compile("is-revealed"))
        last.scroll_into_view_if_needed()
        expect(last).to_have_class(re.compile("is-revealed"))

        still = self.page(viewport={"width": 1440, "height": 900}, reduced_motion="reduce")
        still.goto(self.live_server_url + "/boutique/")
        expect(still.locator("html")).not_to_have_class(re.compile("motion"))
        self.assertEqual(still.locator(".pcard[data-reveal]").count(), 0)
        expect(still.locator(".pcard").last).to_have_css("opacity", "1")
