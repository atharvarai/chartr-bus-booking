from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase

User = get_user_model()


class AuthTests(APITestCase):
    def test_register_returns_token_that_authenticates(self):
        resp = self.client.post(
            "/api/auth/register/",
            {"username": "asha", "email": "asha@example.com", "password": "bus-ride-2026"},
        )
        self.assertEqual(resp.status_code, 201)
        self.assertNotIn("password", resp.data["user"])

        self.client.credentials(HTTP_AUTHORIZATION=f"Token {resp.data['token']}")
        me = self.client.get("/api/auth/me/")
        self.assertEqual(me.data["username"], "asha")

    def test_register_rejects_weak_password_and_duplicate_username(self):
        resp = self.client.post("/api/auth/register/", {"username": "asha", "password": "123"})
        self.assertEqual(resp.status_code, 400)

        User.objects.create_user("ravi", password="bus-ride-2026")
        resp = self.client.post("/api/auth/register/", {"username": "ravi", "password": "bus-ride-2026"})
        self.assertEqual(resp.status_code, 400)

    def test_login_and_logout(self):
        User.objects.create_user("asha", password="bus-ride-2026")

        bad = self.client.post("/api/auth/login/", {"username": "asha", "password": "wrong"})
        self.assertEqual(bad.status_code, 400)

        resp = self.client.post("/api/auth/login/", {"username": "asha", "password": "bus-ride-2026"})
        self.assertEqual(resp.status_code, 200)
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {resp.data['token']}")

        self.assertEqual(self.client.post("/api/auth/logout/").status_code, 204)
        self.assertEqual(self.client.get("/api/auth/me/").status_code, 401)

    def test_me_requires_auth(self):
        self.assertEqual(self.client.get("/api/auth/me/").status_code, 401)
