"""Every error the API can show must be readable in both languages."""

import ast
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase, TestCase
from rest_framework.test import APIClient

from app.identity.models import User
from app.messages import ARABIC_MESSAGES

# Email wording is written in both languages where it is sent.
EMAIL_TEXT_NAMES = {"body", "email_note", "EMAIL_EXPIRY_NOTES"}


def sentences_in(tree: ast.AST) -> set[str]:
    """Find sentence-like literals that a person could see as an error."""
    skipped = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef)) and ast.get_docstring(
            node
        ):
            skipped.add(id(node.body[0].value))
        is_email = isinstance(node, ast.Assign) and ast.unparse(node.targets[0]) in EMAIL_TEXT_NAMES
        is_log = isinstance(node, ast.Call) and ast.unparse(node.func).startswith("logger.")
        # ValueError marks a programming mistake; it never reaches a response.
        is_internal = isinstance(node, ast.Call) and ast.unparse(node.func) == "ValueError"
        if is_email or is_log or is_internal or isinstance(node, ast.JoinedStr):
            skipped.update(id(child) for child in ast.walk(node))
    return {
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and id(node) not in skipped
        and node.value[:1].isupper()
        and " " in node.value
        and node.value.endswith(".")
    }


class ArabicCoverageTests(SimpleTestCase):
    def test_every_server_message_has_an_arabic_version(self) -> None:
        sentences = set()
        for path in Path(settings.BASE_DIR, "app").rglob("*.py"):
            if not {"tests", "migrations"} & set(path.parts) and path.name != "messages.py":
                sentences |= sentences_in(ast.parse(path.read_text(encoding="utf-8")))
        self.assertGreater(len(sentences), 80)
        self.assertEqual(sorted(sentences - set(ARABIC_MESSAGES)), [])

    def test_arabic_versions_are_arabic(self) -> None:
        for english, arabic in ARABIC_MESSAGES.items():
            with self.subTest(message=english):
                self.assertRegex(arabic, "[\u0600-\u06ff]")


class RequestLanguageTests(TestCase):
    def setUp(self) -> None:
        self.password = "Private language phrase 208!"
        user = User.objects.create_user(
            "reader@example.com",
            self.password,
            display_name="Reader",
            language="en",
            email_verified=True,
        )
        self.guest = APIClient()
        self.member = APIClient()
        self.member.force_authenticate(user)

    def register(self, language: str, **overrides: str) -> dict:
        body = {
            "display_name": "Newcomer",
            "email": "newcomer@example.com",
            "password": self.password,
            "language": "en",
            "timezone": "UTC",
            **overrides,
        }
        response = self.guest.post(
            "/api/v1/auth/register/", body, format="json", HTTP_ACCEPT_LANGUAGE=language
        )
        self.assertEqual(response.status_code, 400)
        return response.json()

    def test_messages_follow_the_language_of_the_page(self) -> None:
        taken = {"display_name": "Reader"}
        self.assertIn("already taken", self.register("en", **taken)["display_name"][0])
        self.assertIn("الاسم مستخدم", self.register("ar", **taken)["display_name"][0])

    def test_framework_messages_are_arabic_too(self) -> None:
        for overrides in (
            {"password": "short"},
            {"password": "reader reader 1", "display_name": "Reader reader 1"},
            {"password": "123456789012345"},
            {"email": "not-an-email"},
            {"display_name": ""},
            {"display_name": "x" * 101},
        ):
            with self.subTest(overrides=overrides):
                for messages in self.register("ar", **overrides).values():
                    for message in messages:
                        self.assertNotRegex(message, "[A-Za-z]{3}")

    def test_errors_outside_forms_are_arabic(self) -> None:
        guest = APIClient(enforce_csrf_checks=True)
        for response in (
            guest.get("/api/v1/accounts/", HTTP_ACCEPT_LANGUAGE="ar"),
            guest.post("/api/v1/auth/login/", {}, format="json", HTTP_ACCEPT_LANGUAGE="ar"),
            self.member.get("/api/v1/accounts/999/", HTTP_ACCEPT_LANGUAGE="ar"),
            self.member.get("/api/v1/accounts/?page=999", HTTP_ACCEPT_LANGUAGE="ar"),
        ):
            with self.subTest(status=response.status_code):
                self.assertGreaterEqual(response.status_code, 400)
                self.assertNotRegex(response.json()["detail"], "[A-Za-z]{3}")

    def test_missing_record_does_not_name_internal_tables(self) -> None:
        response = self.member.get("/api/v1/accounts/999/")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["detail"], "This item was not found. Refresh the page.")
