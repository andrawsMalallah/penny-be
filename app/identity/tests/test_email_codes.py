import re

from django.core import mail
from django.test import SimpleTestCase

from app.identity.services.email_codes import send_code_email


class CodeEmailTests(SimpleTestCase):
    def send(self, language: str, note: str = "") -> mail.EmailMultiAlternatives:
        delivered = send_code_email(
            "reader@example.com", language, "Subject", "Your code:", "012345", note
        )
        self.assertTrue(delivered)
        return mail.outbox[-1]

    def test_code_stands_alone_so_selecting_it_copies_only_the_code(self) -> None:
        for language in ("en", "ar"):
            with self.subTest(language=language):
                message = self.send(language)
                self.assertIn("012345", message.body.splitlines())
                html, content_type = message.alternatives[0]
                self.assertEqual(content_type, "text/html")
                # Its own block holds nothing else, not even spaces around the digits.
                self.assertEqual(len(re.findall(r">012345</div>", html)), 1)
                self.assertNotIn("012345", message.subject)

    def test_layout_follows_the_language_but_the_code_reads_left_to_right(self) -> None:
        arabic = self.send("ar").alternatives[0][0]
        self.assertIn('dir="rtl"', arabic)
        self.assertRegex(arabic, r'<div dir="ltr"[^>]*>012345</div>')
        self.assertIn("ينتهي خلال 10 دقائق", arabic)
        self.assertNotIn('dir="rtl"', self.send("en").alternatives[0][0])

    def test_extra_note_is_in_both_versions(self) -> None:
        message = self.send("en", "You can ignore this email.")
        self.assertIn("You can ignore this email.", message.body)
        self.assertIn("You can ignore this email.", message.alternatives[0][0])
