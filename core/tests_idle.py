from unittest import mock

from django.test import TestCase, override_settings
from django.urls import reverse

from core.idle import SESSION_KEY
from core.testing import make_staff


@override_settings(WESKA_STAFF_IDLE_TIMEOUT=900)
class StaffIdleTimeoutTests(TestCase):
    def setUp(self):
        self.staff = make_staff(None, "orders.view_order")
        self.client.force_login(self.staff)
        self.dashboard = reverse("backoffice:dashboard")

    def at(self, seconds):
        return mock.patch("core.idle.time.time", return_value=1_000_000 + seconds)

    def test_activity_slides_the_deadline(self):
        with self.at(0):
            self.assertEqual(self.client.get(self.dashboard).status_code, 200)
        with self.at(14 * 60):
            self.assertEqual(self.client.get(self.dashboard).status_code, 200)
        with self.at(28 * 60):  # 14 min after the last page: still signed in
            self.assertEqual(self.client.get(self.dashboard).status_code, 200)

    def test_fifteen_idle_minutes_sign_the_team_member_out(self):
        with self.at(0):
            self.client.get(self.dashboard)
        with self.at(15 * 60 + 1):
            response = self.client.get(self.dashboard + "?vue=1")
        self.assertRedirects(response, reverse("backoffice:login") + "?expiree=1&next=%2Fgestion%2F%3Fvue%3D1", fetch_redirect_response=False)
        self.assertNotIn("_auth_user_id", self.client.session)
        page = self.client.get(response["Location"])
        self.assertContains(page, "15 minutes sans activité")

    def test_htmx_and_status_requests_are_redirected_cleanly(self):
        with self.at(0):
            self.client.get(self.dashboard)
        with self.at(16 * 60):
            response = self.client.get(self.dashboard, HTTP_HX_REQUEST="true")
        self.assertEqual(response.status_code, 204)
        self.assertTrue(response["HX-Redirect"].startswith(reverse("backoffice:login") + "?expiree=1"))

    def test_status_check_does_not_count_as_activity_but_staying_does(self):
        url = reverse("backoffice:session")
        with self.at(0):
            self.client.get(self.dashboard)
        with self.at(14 * 60):
            self.assertEqual(self.client.get(url).json()["seconds_left"], 60)
        with self.at(14 * 60 + 30):
            self.assertEqual(self.client.post(url).json()["seconds_left"], 900)
        with self.at(16 * 60):
            self.assertEqual(self.client.get(self.dashboard).status_code, 200)
        with self.at(40 * 60):
            response = self.client.get(url, HTTP_ACCEPT="application/json")
        self.assertEqual(response.status_code, 401)

    def test_expired_team_member_browses_the_shop_as_a_visitor(self):
        with self.at(0):
            self.client.get(self.dashboard)
        with self.at(20 * 60):
            response = self.client.get(reverse("home"))
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_customers_are_not_concerned(self):
        from django.contrib.auth import get_user_model

        customer = get_user_model().objects.create_user("cliente", password="x")
        self.client.force_login(customer)
        with self.at(0):
            self.client.get(reverse("home"))
        self.assertNotIn(SESSION_KEY, self.client.session)

    def test_warning_dialog_is_on_team_pages(self):
        self.assertContains(self.client.get(self.dashboard), "data-bo-idle")
