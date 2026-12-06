from django.conf import settings
from django.test import TestCase
from django.urls import reverse

from backoffice.views_sales import spreadsheet_safe
from core.testing import make_staff
from orders.models import Customer


class SpreadsheetInjectionTests(TestCase):
    def test_formulas_are_neutralised_but_numbers_kept(self):
        self.assertEqual(spreadsheet_safe('=HYPERLINK("http://x","clic")'), '\'=HYPERLINK("http://x","clic")')
        self.assertEqual(spreadsheet_safe("@SUM(A1)"), "'@SUM(A1)")
        self.assertEqual(spreadsheet_safe("+33 6"), "'+33 6")
        self.assertEqual(spreadsheet_safe("-12,50"), "-12,50")
        self.assertEqual(spreadsheet_safe("Awa"), "Awa")
        self.assertEqual(spreadsheet_safe(12), 12)

    def test_customer_export_cannot_carry_a_formula(self):
        Customer.objects.create(full_name="=cmd|' /C calc'!A0", email="x@example.test")
        self.client.force_login(make_staff(None, "orders.view_customer"))
        content = self.client.get(reverse("backoffice:customer_export")).content.decode("utf-8")
        self.assertIn("'=cmd", content)
        self.assertNotIn(";=cmd", content)

class AdminLoginTests(TestCase):
    def test_technical_admin_login_goes_through_the_team_login(self):
        response = self.client.get("/gestion-technique/login/?next=/gestion-technique/")
        self.assertRedirects(response, reverse("backoffice:login") + "?next=/gestion-technique/", fetch_redirect_response=False, status_code=302)

    def test_reset_links_are_short_lived(self):
        self.assertLessEqual(settings.PASSWORD_RESET_TIMEOUT, 2 * 3600)
