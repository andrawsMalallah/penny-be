"""Old sign-up and sign-in records are cleared by normal use, without a scheduled command."""

from datetime import timedelta
from unittest.mock import patch

from django.contrib.sessions.models import Session
from django.db import DatabaseError
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from app.identity.models import (
    AccountDeletionChallenge,
    CodeRequestLimit,
    EmailChange,
    EmailVerification,
    PasswordReset,
    Registration,
    SignedInSession,
    TwoFactorLogin,
    TwoFactorSettings,
    User,
)
from app.identity.services.old_records import BATCH_SIZE, clear_old_records


class OldRecordTests(TestCase):
    def setUp(self) -> None:
        self.password = "Private tidy phrase 660!"
        self.user = User.objects.create_user(
            "tidy@example.com",
            self.password,
            display_name="Tidy",
            language="en",
            email_verified=True,
        )
        self.make_records("old", timezone.now() - timedelta(days=2))
        self.make_records("recent", timezone.now())

    def make_records(self, label: str, moment) -> None:
        draft = Registration.objects.create(
            email=f"{label}@example.com",
            display_name=label,
            password_hash="hash",
            language="en",
            timezone="UTC",
        )
        Registration.objects.filter(pk=draft.pk).update(created_at=moment)
        EmailVerification.objects.create(email=draft.email, registration=draft)
        CodeRequestLimit.objects.create(identity_hash=label, request_times=[moment.timestamp()])
        CodeRequestLimit.objects.filter(identity_hash=label).update(updated_at=moment)
        expires_at = moment + timedelta(minutes=5)
        session = Session.objects.create(
            session_key=label, session_data="data", expire_date=expires_at
        )
        SignedInSession.objects.create(
            session=session,
            user=self.user,
            generation=0,
            browser="Chrome",
            device="Windows",
            last_active_at=moment,
        )
        TwoFactorLogin.objects.create(
            user=self.user, password_auth_hash="hash", session_generation=0, expires_at=expires_at
        )

    def assert_only_old_records_cleared(self) -> None:
        self.assertFalse(Registration.objects.filter(email="old@example.com").exists())
        self.assertFalse(EmailVerification.objects.filter(email="old@example.com").exists())
        self.assertFalse(CodeRequestLimit.objects.filter(identity_hash="old").exists())
        self.assertFalse(Session.objects.filter(pk="old").exists())
        self.assertFalse(SignedInSession.objects.filter(pk="old").exists())
        self.assertEqual(TwoFactorLogin.objects.count(), 1)
        self.assertTrue(Registration.objects.filter(email="recent@example.com").exists())
        self.assertTrue(EmailVerification.objects.filter(email="recent@example.com").exists())
        self.assertTrue(CodeRequestLimit.objects.filter(identity_hash="recent").exists())
        self.assertTrue(SignedInSession.objects.filter(pk="recent").exists())

    def sign_in(self) -> None:
        response = APIClient().post(
            "/api/v1/auth/login/",
            {"email": "tidy@example.com", "password": self.password},
            format="json",
        )
        self.assertEqual(response.status_code, 200)

    def test_signing_in_clears_old_records(self) -> None:
        self.sign_in()
        self.assert_only_old_records_cleared()

    def test_signing_up_clears_old_records(self) -> None:
        response = APIClient().post(
            "/api/v1/auth/register/",
            {
                "display_name": "Newcomer",
                "email": "newcomer@example.com",
                "password": self.password,
                "language": "en",
                "timezone": "UTC",
            },
            format="json",
        )
        self.assertEqual(response.status_code, 202)
        self.assert_only_old_records_cleared()

    def test_expired_code_hashes_are_cleared_and_live_ones_kept(self) -> None:
        now = timezone.now()
        other = User.objects.create_user("live@example.com", display_name="Live", language="en")
        for model in (PasswordReset, AccountDeletionChallenge, EmailChange):
            with self.subTest(model=model.__name__):
                expired = model.objects.create(
                    user=self.user, code_hash="expired", expires_at=now, failed_attempts=3
                )
                live = model.objects.create(
                    user=other, code_hash="live", expires_at=now + timedelta(minutes=5)
                )
                clear_old_records()
                expired.refresh_from_db()
                live.refresh_from_db()
                self.assertEqual((expired.code_hash, expired.failed_attempts), ("", 3))
                self.assertEqual(live.code_hash, "live")

    def test_expired_two_factor_setup_is_cleared_without_touching_the_active_secret(self) -> None:
        factor = TwoFactorSettings.objects.create(
            user=self.user,
            enabled=True,
            secret_ciphertext="active",
            pending_ciphertext="unfinished",
            pending_expires_at=timezone.now(),
            pending_session_digest="digest",
        )
        clear_old_records()
        factor.refresh_from_db()
        self.assertEqual((factor.pending_ciphertext, factor.secret_ciphertext), ("", "active"))

    def test_large_backlog_is_cleared_a_little_at_a_time(self) -> None:
        moment = timezone.now() - timedelta(days=3)
        CodeRequestLimit.objects.bulk_create(
            CodeRequestLimit(identity_hash=f"backlog-{number}") for number in range(BATCH_SIZE + 5)
        )
        backlog = CodeRequestLimit.objects.filter(identity_hash__startswith="backlog-")
        backlog.update(updated_at=moment)
        clear_old_records()
        self.assertEqual(backlog.count(), 5)
        clear_old_records()
        self.assertEqual(backlog.count(), 0)

    def test_failed_cleanup_does_not_stop_a_sign_in(self) -> None:
        with (
            patch(
                "app.identity.services.old_records.delete_old_records", side_effect=DatabaseError
            ),
            self.assertLogs("app.identity.services.old_records", "WARNING"),
        ):
            self.sign_in()
