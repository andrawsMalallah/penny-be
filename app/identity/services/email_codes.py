"""One lifecycle for emailed codes: sign-up, reset, email change and account deletion.

Callers lock the challenge row first. The row outlives its code because it is also a
lock and proof record; an empty hash is what makes a code unusable.
"""

import uuid
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.core.mail import send_mail
from django.utils import timezone
from django.utils.html import format_html

from app.identity.models import (
    AccountDeletionChallenge,
    EmailChange,
    EmailVerification,
    PasswordReset,
)

INVALID_CODE_MESSAGE = "This code is invalid or expired. Request a new code and try again."
CODE_LIFETIME = timedelta(minutes=10)
MAX_CODE_ATTEMPTS = 5

EMAIL_EXPIRY_NOTES = {
    "en": "It expires in 10 minutes. Do not share it with anyone.",
    "ar": "ينتهي خلال 10 دقائق. لا تشاركه مع أحد.",
}
# Email apps ignore style sheets, so the styles have to be inline. The code is alone in its
# block and spaced by style only: selecting it copies six digits and nothing else.
CODE_EMAIL_HTML = """\
<div dir="{direction}" style="font-family:Arial,sans-serif;font-size:16px;line-height:1.5">
<p>{intro}</p>
<div dir="ltr" style="{code_style}">{code}</div>
<p>{closing}</p>
</div>
"""
CODE_STYLE = (
    "margin:16px 0;text-align:center;font-family:Consolas,Menlo,monospace;"
    "font-size:32px;font-weight:bold;letter-spacing:6px;user-select:all;-webkit-user-select:all"
)

EmailChallenge = EmailVerification | PasswordReset | AccountDeletionChallenge | EmailChange


def send_code_email(
    recipient: str, language: str, subject: str, intro: str, code: str, note: str = ""
) -> bool:
    """Send a code on its own line, in plain text and HTML. True when the provider took it."""
    closing = f"{EMAIL_EXPIRY_NOTES[language]} {note}".strip()
    html = format_html(
        CODE_EMAIL_HTML,
        direction="rtl" if language == "ar" else "ltr",
        intro=intro,
        code_style=CODE_STYLE,
        code=code,
        closing=closing,
    )
    text = f"{intro}\n\n{code}\n\n{closing}"
    sent = send_mail(subject, text, settings.DEFAULT_FROM_EMAIL, [recipient], html_message=html)
    return sent == 1


def restart_challenge(challenge: EmailChallenge) -> uuid.UUID:
    """Invalidate the previous code immediately, even if sending its replacement fails."""
    challenge.generation = uuid.uuid4()
    challenge.code_hash = ""
    challenge.expires_at = None
    challenge.failed_attempts = 0
    challenge.save()
    return challenge.generation


def activate_email_code(challenge: EmailChallenge, code: str) -> None:
    """Accept the code only after its email was sent, so its lifetime starts on delivery."""
    challenge.code_hash = make_password(code)
    challenge.expires_at = timezone.now() + CODE_LIFETIME
    challenge.save(update_fields=["code_hash", "expires_at"])


def accepts_email_code(challenge: EmailChallenge) -> bool:
    return bool(
        challenge.code_hash
        and challenge.expires_at is not None
        and challenge.expires_at > timezone.now()
        and challenge.failed_attempts < MAX_CODE_ATTEMPTS
    )


def record_wrong_code(challenge: EmailChallenge) -> None:
    challenge.failed_attempts += 1
    if challenge.failed_attempts >= MAX_CODE_ATTEMPTS:
        challenge.code_hash = ""
    challenge.save(update_fields=["failed_attempts", "code_hash"])


def consume_email_code(challenge: EmailChallenge) -> None:
    challenge.code_hash = ""
    challenge.save(update_fields=["code_hash"])
