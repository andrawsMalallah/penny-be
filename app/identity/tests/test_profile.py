"""A signed-in user changes their own name, password and email."""

import re
from datetime import timedelta
from unittest.mock import patch

import pyotp
from django.core import mail
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from app.identity.models import (
    AccountDeletionChallenge,
    PasswordReset,
    TwoFactorSettings,
    User,
)


class ProfileTests(TestCase):
    def setUp(self) -> None:
        self.password = "Current profile phrase 482!"
        self.user = User.objects.create_user(
            "owner@example.com",
            self.password,
            display_name="Owner",
            language="en",
            email_verified=True,
        )
        self.client = APIClient(enforce_csrf_checks=True)
        self.sign_in(self.client)

    def post(self, path: str, body: dict | None = None, client: APIClient | None = None):
        client = client or self.client
        token = client.get("/api/v1/auth/csrf/").json()["csrf_token"]
        return client.post(
            f"/api/v1/auth/{path}/", body or {}, format="json", HTTP_X_CSRFTOKEN=token
        )

    def sign_in(self, client: APIClient, **overrides: str) -> int:
        body = {"email": "owner@example.com", "password": self.password, **overrides}
        return self.post("login", body, client).status_code

    def signed_in(self, client: APIClient) -> bool:
        return client.get("/api/v1/auth/me/").status_code == 200

    def request_email(self, email: str = "new@example.com", **overrides: str):
        return self.post(
            "email-change", {"email": email, "current_password": self.password, **overrides}
        )

    def last_code(self) -> str:
        return re.search(r"(?m)^[0-9]{6}$", mail.outbox[-1].body)[0]

    def pending_email(self) -> str | None:
        return self.client.get("/api/v1/auth/email-change/").json()["pending_email"]

    def test_name_changes_and_stays_unique(self) -> None:
        User.objects.create_user("other@example.com", display_name="Sara Ali", language="en")
        response = self.post("name", {"display_name": "  New   Name "})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["display_name"], "New Name")
        self.assertEqual(self.post("name", {"display_name": "NEW name"}).status_code, 200)
        taken = self.post("name", {"display_name": "sara ali"})
        self.assertEqual(taken.status_code, 400)
        self.assertIn("already taken", taken.json()["display_name"][0])

    def test_password_change_needs_the_old_password(self) -> None:
        body = {"current_password": "wrong", "new_password": "Fresh profile phrase 913!"}
        response = self.post("password", body)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(list(response.json()), ["current_password"])
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(self.password))

    def test_new_password_must_be_strong_and_different(self) -> None:
        for new_password in ("short", self.password, "owner@example.com"):
            with self.subTest(new_password=new_password):
                response = self.post(
                    "password",
                    {"current_password": self.password, "new_password": new_password},
                )
                self.assertEqual(response.status_code, 400)
                self.assertEqual(list(response.json()), ["new_password"])

    def test_password_change_keeps_this_browser_and_signs_out_others(self) -> None:
        other = APIClient(enforce_csrf_checks=True)
        self.sign_in(other)
        self.post("password-reset", {"email": self.user.email}, APIClient())
        body = {"current_password": self.password, "new_password": "Fresh profile phrase 913!"}
        self.assertEqual(self.post("password", body).status_code, 204)
        self.assertTrue(self.signed_in(self.client))
        self.assertFalse(self.signed_in(other))
        self.assertEqual(self.sign_in(APIClient()), 401)
        self.assertEqual(self.sign_in(APIClient(), password="Fresh profile phrase 913!"), 200)
        # A reset code requested before the change must not undo it.
        self.assertEqual(PasswordReset.objects.get().code_hash, "")

    def test_password_guesses_are_limited(self) -> None:
        body = {"current_password": "wrong", "new_password": "Fresh profile phrase 913!"}
        for _ in range(10):
            self.assertEqual(self.post("password", body).status_code, 400)
        self.assertEqual(self.post("password", body).status_code, 429)

    def test_email_changes_only_after_its_code_is_entered(self) -> None:
        self.assertEqual(self.request_email("NEW@example.com").status_code, 202)
        self.assertEqual(mail.outbox[-1].to, ["new@example.com"])
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "owner@example.com")
        self.assertEqual(self.pending_email(), "new@example.com")
        response = self.post("email-change/confirm", {"code": self.last_code()})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["email"], "new@example.com")
        self.assertIsNone(self.pending_email())
        self.assertTrue(self.signed_in(self.client))
        self.assertEqual(self.sign_in(APIClient()), 401)
        self.assertEqual(self.sign_in(APIClient(), email="new@example.com"), 200)

    def test_old_address_is_told_and_its_codes_stop_working(self) -> None:
        self.post("password-reset", {"email": self.user.email}, APIClient())
        self.post("account-deletion/request", {"current_password": self.password})
        self.request_email()
        self.post("email-change/confirm", {"code": self.last_code()})
        self.assertEqual(mail.outbox[-1].to, ["owner@example.com"])
        self.assertNotIn("new@example.com", mail.outbox[-1].body)
        self.assertEqual(PasswordReset.objects.get().code_hash, "")
        self.assertEqual(AccountDeletionChallenge.objects.get().code_hash, "")

    def test_email_change_needs_the_password_and_a_free_different_address(self) -> None:
        User.objects.create_user("used@example.com", display_name="Used", language="en")
        for body, field in (
            ({"current_password": "wrong"}, "current_password"),
            ({"email": "USED@example.com"}, "email"),
            ({"email": "Owner@example.com"}, "email"),
        ):
            with self.subTest(body=body):
                response = self.request_email(**body)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(list(response.json()), [field])
        self.assertEqual(mail.outbox, [])

    def test_mistyped_address_can_be_corrected_or_cancelled(self) -> None:
        self.request_email("mistyped@example.com")
        old_code = self.last_code()
        self.assertEqual(self.request_email("right@example.com").status_code, 202)
        self.assertEqual(self.pending_email(), "right@example.com")
        self.assertEqual(self.post("email-change/confirm", {"code": old_code}).status_code, 400)
        code = self.last_code()
        self.assertEqual(self.post("email-change/cancel").status_code, 204)
        self.assertIsNone(self.pending_email())
        self.assertEqual(self.post("email-change/confirm", {"code": code}).status_code, 400)

    def test_wrong_and_expired_codes_do_not_change_the_email(self) -> None:
        self.request_email()
        code = self.last_code()
        wrong = "000000" if code != "000000" else "111111"
        with patch(
            "app.identity.services.email_codes.timezone.now",
            return_value=timezone.now() + timedelta(minutes=11),
        ):
            self.assertEqual(self.post("email-change/confirm", {"code": code}).status_code, 400)
        for _ in range(5):
            self.assertEqual(self.post("email-change/confirm", {"code": wrong}).status_code, 400)
        self.assertEqual(self.post("email-change/confirm", {"code": code}).status_code, 400)
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "owner@example.com")

    def test_address_taken_while_waiting_is_explained(self) -> None:
        self.request_email()
        User.objects.create_user("new@example.com", display_name="Faster", language="en")
        response = self.post("email-change/confirm", {"code": self.last_code()})
        self.assertEqual(response.status_code, 400)
        self.assertIn("already has an account", response.json()["code"][0])

    def turn_on_two_factor(self) -> tuple[pyotp.TOTP, list[str]]:
        secret = self.post("2fa/setup", {"password": self.password}).json()["secret"]
        factor = pyotp.TOTP(secret)
        codes = self.post("2fa/enable", {"otp": factor.now()}).json()["recovery_codes"]
        # Setting it up already used this moment's code.
        TwoFactorSettings.objects.update(last_timecode=-1)
        return factor, codes

    def test_two_factor_also_guards_the_password(self) -> None:
        factor, codes = self.turn_on_two_factor()
        body = {"current_password": self.password, "new_password": "Fresh profile phrase 913!"}
        for proof in ({}, {"otp": ""}, {"otp": "000000"}, {"otp": "f" * 16, "recovery": True}):
            with self.subTest(proof=proof):
                refused = self.post("password", {**body, **proof})
                self.assertEqual(refused.status_code, 400)
                self.assertEqual(list(refused.json()), ["otp"])
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(self.password))
        weak = self.post("password", {**body, "new_password": "short", "otp": factor.now()})
        self.assertEqual(list(weak.json()), ["new_password"])
        mail.outbox.clear()
        # The refused attempt above did not use up the code.
        self.assertEqual(self.post("password", {**body, "otp": factor.now()}).status_code, 204)
        # The user decided that changing a password sends no email.
        self.assertEqual(mail.outbox, [])
        body = {"current_password": body["new_password"], "new_password": self.password}
        self.assertEqual(
            self.post("password", {**body, "otp": codes[0], "recovery": True}).status_code, 204
        )

    def test_two_factor_also_guards_the_email(self) -> None:
        factor, _ = self.turn_on_two_factor()
        mail.outbox.clear()
        for proof in ({}, {"otp": "000000"}):
            refused = self.request_email(**proof)
            self.assertEqual(refused.status_code, 400)
            self.assertEqual(list(refused.json()), ["otp"])
        self.assertEqual(mail.outbox, [])
        self.assertIsNone(self.pending_email())
        self.assertEqual(self.request_email(otp=factor.now()).status_code, 202)
        confirmed = self.post("email-change/confirm", {"code": self.last_code()})
        self.assertEqual(confirmed.status_code, 200)

    def test_changes_require_sign_in_and_csrf(self) -> None:
        paths = ("name", "password", "email-change", "email-change/confirm", "email-change/cancel")
        for path in paths:
            with self.subTest(path=path):
                self.assertEqual(self.post(path, client=APIClient()).status_code, 403)
                response = self.client.post(f"/api/v1/auth/{path}/", {}, format="json")
                self.assertEqual(response.status_code, 403)
        self.assertEqual(APIClient().get("/api/v1/auth/email-change/").status_code, 403)
