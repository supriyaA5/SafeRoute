"""Automated tests for SafeRoute Flask application."""

import os
import re
import tempfile
import unittest
from unittest.mock import patch

import db
from app import create_app
from services import ExternalServiceError


class SafeRouteTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp_db_fd, self.tmp_db_path = tempfile.mkstemp(suffix=".db")
        os.close(self.tmp_db_fd)
        os.environ["SAFEROUTE_DB_PATH"] = self.tmp_db_path
        self.app = create_app()
        self.app.config["TESTING"] = True
        self.client = self.app.test_client()

    def tearDown(self):
        os.environ.pop("SAFEROUTE_DB_PATH", None)
        if os.path.exists(self.tmp_db_path):
            os.remove(self.tmp_db_path)

    def _get_csrf(self, html_text):
        match = re.search(r'name="csrf_token"\s+value="([^"]+)"', html_text)
        if not match:
            match = re.search(r'<meta name="csrf-token" content="([^"]+)"', html_text)
        self.assertIsNotNone(match, "CSRF token not found in response HTML")
        return match.group(1)

    def _register_user(self, username="alice_s", email="alice@example.com", password="Password123!"):
        res = self.client.get("/register")
        token = self._get_csrf(res.get_data(as_text=True))
        return self.client.post(
            "/register",
            data={
                "csrf_token": token,
                "full_name": "Alice Student",
                "username": username,
                "email": email,
                "password": password,
                "confirm_password": password,
            },
            follow_redirects=False,
        )

    def _login(self, identifier="alice_s", password="Password123!"):
        res = self.client.get("/login")
        token = self._get_csrf(res.get_data(as_text=True))
        return self.client.post(
            "/login",
            data={"csrf_token": token, "identifier": identifier, "password": password},
            follow_redirects=False,
        )

    def test_homepage_and_db_tables(self):
        res = self.client.get("/")
        self.assertEqual(res.status_code, 200)
        html = res.get_data(as_text=True)
        self.assertIn("SafeRoute", html)
        self.assertIn("Your Journey, Your Safety.", html)
        self.assertIn("Get Started", html)
        self.assertIn("Interactive Route Planner", html)
        self.assertIn("Nearby Emergency Facilities", html)
        self.assertIn("Community Safety Reports", html)
        self.assertIn("About SafeRoute", html)

        with db.db_readonly() as conn:
            tables = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
        self.assertTrue(
            {"users", "login_history", "report_categories", "safety_reports"}.issubset(tables)
        )

    def test_register_login_logout_and_password_hashing(self):
        reg_res = self._register_user()
        self.assertEqual(reg_res.status_code, 302)
        self.assertIn("/login", reg_res.location)

        with db.db_readonly() as conn:
            row = conn.execute(
                "SELECT username, password_hash, role FROM users WHERE username = ?",
                ("alice_s",),
            ).fetchone()
        self.assertIsNotNone(row)
        self.assertNotEqual(row["password_hash"], "Password123!")
        self.assertEqual(row["role"], "user")

        bad_login = self._login(password="WrongPass99")
        self.assertEqual(bad_login.status_code, 401)

        good_login = self._login()
        self.assertEqual(good_login.status_code, 302)

        my_reports = self.client.get("/my-reports")
        self.assertEqual(my_reports.status_code, 200)
        self.assertIn("Alice Student", my_reports.get_data(as_text=True))

        token = self._get_csrf(my_reports.get_data(as_text=True))
        logout_res = self.client.post("/logout", data={"csrf_token": token})
        self.assertEqual(logout_res.status_code, 302)

        after_logout = self.client.get("/my-reports")
        self.assertEqual(after_logout.status_code, 302)
        self.assertIn("/login", after_logout.location)

    def test_protected_routes_and_admin_dashboard(self):
        self.assertEqual(self.client.get("/my-reports").status_code, 302)
        self.assertEqual(self.client.get("/report").status_code, 302)
        self.assertEqual(self.client.get("/admin").status_code, 302)
        self.assertEqual(self.client.get("/api/admin/reports").status_code, 401)

        # Register normal user -> cannot access /admin
        self._register_user()
        self._login()
        self.assertEqual(self.client.get("/admin").status_code, 403)
        self.assertEqual(self.client.get("/api/admin/reports").status_code, 403)

        # Logout normal user
        home_html = self.client.get("/").get_data(as_text=True)
        self.client.post("/logout", data={"csrf_token": self._get_csrf(home_html)})

        # One-time admin setup
        setup_page = self.client.get("/admin-setup")
        self.assertEqual(setup_page.status_code, 200)
        setup_token = self._get_csrf(setup_page.get_data(as_text=True))
        setup_res = self.client.post(
            "/admin-setup",
            data={
                "csrf_token": setup_token,
                "full_name": "Campus Admin",
                "username": "campus_admin",
                "email": "admin@example.com",
                "password": "AdminPassword123!",
                "confirm_password": "AdminPassword123!",
            },
        )
        self.assertEqual(setup_res.status_code, 302)

        # Admin setup is locked once an admin exists
        self.assertEqual(self.client.get("/admin-setup").status_code, 302)

        # Login as admin
        login_res = self._login("campus_admin", "AdminPassword123!")
        self.assertEqual(login_res.status_code, 302)
        self.assertIn("/admin", login_res.location)

        admin_res = self.client.get("/admin")
        self.assertEqual(admin_res.status_code, 200)
        self.assertIn("Admin Dashboard", admin_res.get_data(as_text=True))

    def test_community_reports_crud_and_admin_deletion(self):
        self._register_user()
        self._login()

        home_html = self.client.get("/").get_data(as_text=True)
        csrf_token = self._get_csrf(home_html)

        # Invalid report rejected
        bad_res = self.client.post(
            "/api/reports",
            json={"location_name": "A", "category": "bad_cat", "description": "short"},
            headers={"X-CSRFToken": csrf_token},
        )
        self.assertEqual(bad_res.status_code, 400)

        # Valid report created
        good_res = self.client.post(
            "/api/reports",
            json={
                "location_name": "North Campus Footpath",
                "category": "poorly_lit",
                "description": "Streetlights have been out for three days near the hostel lane.",
                "latitude": 28.688,
                "longitude": 77.211,
            },
            headers={"X-CSRFToken": csrf_token},
        )
        self.assertEqual(good_res.status_code, 201)
        report_id = good_res.get_json()["report"]["id"]

        # Public GET reports returns it
        list_res = self.client.get("/api/reports?category=poorly_lit")
        self.assertEqual(list_res.status_code, 200)
        self.assertEqual(list_res.get_json()["total"], 1)

        # Logout and login as admin to moderate and delete
        self.client.post("/logout", data={"csrf_token": csrf_token})
        setup_html = self.client.get("/admin-setup").get_data(as_text=True)
        self.client.post(
            "/admin-setup",
            data={
                "csrf_token": self._get_csrf(setup_html),
                "full_name": "Admin User",
                "username": "admin_user",
                "email": "admin2@example.com",
                "password": "AdminPassword123!",
                "confirm_password": "AdminPassword123!",
            },
        )
        self._login("admin_user", "AdminPassword123!")

        admin_html = self.client.get("/admin").get_data(as_text=True)
        self.assertIn("North Campus Footpath", admin_html)
        admin_csrf = self._get_csrf(admin_html)

        del_res = self.client.post(
            f"/admin/reports/{report_id}/delete",
            data={"csrf_token": admin_csrf},
            follow_redirects=True,
        )
        self.assertEqual(del_res.status_code, 200)
        self.assertEqual(self.client.get("/api/reports").get_json()["total"], 0)

    def test_routes_and_facilities_error_handling_no_fake_data(self):
        # Missing/invalid params return 400
        self.assertEqual(self.client.get("/api/routes").status_code, 400)
        self.assertEqual(
            self.client.get(
                "/api/routes?start_lat=28.6&start_lon=77.2&end_lat=28.7&end_lon=77.3&mode=teleport"
            ).status_code,
            400,
        )
        self.assertEqual(self.client.get("/api/facilities?lat=999&lon=77.2").status_code, 400)

        # Upstream service failure returns 503 with clear message (never fake routes/facilities)
        with patch("app.fetch_routes", side_effect=ExternalServiceError("Routing service unreachable")):
            res = self.client.get(
                "/api/routes?start_lat=28.61&start_lon=77.20&end_lat=28.63&end_lon=77.22&mode=driving"
            )
            self.assertEqual(res.status_code, 503)
            self.assertIn("unreachable", res.get_json()["error"])

        with patch(
            "app.fetch_emergency_facilities",
            side_effect=ExternalServiceError("Overpass unavailable"),
        ):
            res = self.client.get("/api/facilities?lat=28.61&lon=77.20&radius=2000")
            self.assertEqual(res.status_code, 503)
            self.assertIn("Overpass", res.get_json()["error"])


if __name__ == "__main__":
    unittest.main()
