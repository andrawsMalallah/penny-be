"""Email-code recovery with session-bound proof and transactional consumption."""

import secrets
import uuid

from django.contrib.auth.hashers import check_password
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from app.identity.models import PasswordReset, User
from app.identity.services.email_codes import (
    INVALID_CODE_MESSAGE,
    accepts_email_code,
    activate_email_code,
    consume_email_code,
    record_wrong_code,
    restart_challenge,
    send_code_email,
)
from app.identity.services.registration import enforce_request_limit
from app.identity.services.sessions import revoke_user_sessions

GENERIC_RESET_MESSAGE = (
    "If this address has an eligible account, a password reset code will be sent."
)
SAME_PASSWORD_MESSAGE = "Choose a password different from your current one."


def lock_password_reset(user: User) -> PasswordReset | None:
    return PasswordReset.objects.select_for_update().filter(user=user).first()


def cancel_password_reset(challenge: PasswordReset | None) -> None:
    """Make a locked reset unusable, including one whose code was already accepted."""
    if challenge is not None:
        challenge.verified = False
        restart_challenge(challenge)


def request_password_reset(email: str, remote_address: str) -> str:
    # Counters commit before email delivery; failures cannot grant extra sends.
    enforce_request_limit(f"reset:ip:{remote_address}", 20)
    enforce_request_limit(f"reset:email:{email}", 3)
    user = User.objects.filter(email=email, is_active=True, email_verified=True).first()
    if user is None:
        # An unusable reference keeps the response identical for unknown addresses.
        return str(uuid.uuid4())
    code = f"{secrets.randbelow(1_000_000):06d}"
    with transaction.atomic():
        PasswordReset.objects.get_or_create(user=user)
        challenge = PasswordReset.objects.select_for_update().get(user=user)
        challenge.verified = False
        generation = restart_challenge(challenge)
    if user.language == "ar":
        subject = "إعادة تعيين كلمة مرور Penny"
        intro = "رمز إعادة تعيين كلمة المرور في Penny هو:"
        email_note = "إذا لم تطلب تغيير كلمة المرور، يمكنك تجاهل هذه الرسالة."
    else:
        subject = "Reset your Penny password"
        intro = "Your Penny password reset code is:"
        email_note = "If you did not request a password reset, you can ignore this email."
    try:
        delivered = send_code_email(user.email, user.language, subject, intro, code, email_note)
    except Exception:
        # Preserve the generic response for unknown addresses and failed delivery alike.
        delivered = False
    if delivered:
        with transaction.atomic():
            challenge = PasswordReset.objects.select_for_update().get(user=user)
            if challenge.generation == generation:
                activate_email_code(challenge, code)
    return str(generation)


def verify_reset_code(generation: str | None, code: str) -> None:
    verified = False
    with transaction.atomic():
        challenge = PasswordReset.objects.select_for_update().filter(generation=generation).first()
        if challenge is not None and accepts_email_code(challenge):
            if check_password(code, challenge.code_hash):
                consume_email_code(challenge)
                challenge.verified = True
                challenge.save(update_fields=["verified"])
                verified = True
            else:
                record_wrong_code(challenge)
    # Raise after committing so invalid attempts cannot roll back their own counter.
    if not verified:
        raise ValidationError({"code": INVALID_CODE_MESSAGE})


def complete_password_reset(generation: str | None, password: str) -> None:
    with transaction.atomic():
        challenge = PasswordReset.objects.select_for_update().filter(generation=generation).first()
        if (
            challenge is None
            or not challenge.verified
            or challenge.expires_at is None
            or challenge.expires_at <= timezone.now()
        ):
            raise ValidationError({"code": INVALID_CODE_MESSAGE})
        user = User.objects.select_for_update().get(pk=challenge.user_id)
        if not user.is_active or not user.email_verified:
            raise ValidationError({"code": INVALID_CODE_MESSAGE})
        try:
            validate_password(password, user)
        except DjangoValidationError as error:
            raise ValidationError({"password": error.messages}) from error
        if user.check_password(password):
            raise ValidationError({"password": [SAME_PASSWORD_MESSAGE]})
        user.set_password(password)
        user.save(update_fields=["password"])
        revoke_user_sessions(user)
        # Django rejects old sessions by their auth hash on their next request.
        # Do not call update_session_auth_hash: recovery must sign out every device.
        cancel_password_reset(challenge)
