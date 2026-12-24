"""Registration state lives in PostgreSQL; email is sent without a worker."""

import secrets
import uuid

from django.contrib.auth import authenticate
from django.contrib.auth.hashers import check_password, make_password
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.crypto import salted_hmac
from rest_framework.exceptions import APIException, ValidationError

from app.identity.errors import CodeRequestLimit as RequestLimitExceeded
from app.identity.errors import InvalidCredentials, LoginAttemptLimit, ServiceUnavailable
from app.identity.models import CodeRequestLimit, EmailVerification, Registration, User
from app.identity.services.email_codes import (
    INVALID_CODE_MESSAGE,
    accepts_email_code,
    activate_email_code,
    consume_email_code,
    record_wrong_code,
    restart_challenge,
    send_code_email,
)

GENERIC_REQUEST_MESSAGE = "If this address can be registered, a verification code has been sent."
EMAIL_TAKEN_MESSAGE = "This email already has an account. Sign in or reset your password."
NAME_TAKEN_MESSAGE = "This name is already taken. Choose another name."
DRAFT_ENDED_MESSAGE = "This sign-up is no longer active. Please sign up again."


def enforce_request_limit(
    identity: str,
    maximum: int,
    window_seconds: int = 3600,
    error_type: type[APIException] = RequestLimitExceeded,
) -> None:
    identity_hash = salted_hmac(
        "penny.code-request-limit", identity, algorithm="sha256"
    ).hexdigest()
    with transaction.atomic():
        # One locked step: clearing old records may delete the row at any moment before it.
        bucket, _ = CodeRequestLimit.objects.select_for_update().get_or_create(
            identity_hash=identity_hash
        )
        now = timezone.now().timestamp()
        recent = [stamp for stamp in bucket.request_times if stamp > now - window_seconds]
        if len(recent) >= maximum:
            raise error_type()
        bucket.request_times = [*recent, now]
        bucket.save(update_fields=["request_times", "updated_at"])


def authenticate_user(email: str, password: str, remote_address: str) -> User:
    enforce_request_limit(f"login:ip:{remote_address}", 30, 900, LoginAttemptLimit)
    enforce_request_limit(f"login:email:{email}", 10, 900, LoginAttemptLimit)
    # Django's backend handles password checking and nonexistent-user timing mitigation.
    user = authenticate(email=email, password=password)
    if user is None or not user.email_verified:
        raise InvalidCredentials()
    return user


def lock_verification(email: str) -> EmailVerification:
    # Uniqueness handles simultaneous first requests; callers lock inside a transaction.
    challenge, _ = EmailVerification.objects.select_for_update().get_or_create(email=email)
    return challenge


def prepare_code(registration: Registration) -> tuple[str, uuid.UUID]:
    code = f"{secrets.randbelow(1_000_000):06d}"
    with transaction.atomic():
        challenge = lock_verification(registration.email)
        challenge.registration = registration
        generation = restart_challenge(challenge)
    return code, generation


def send_registration_code(registration: Registration, code: str, generation: uuid.UUID) -> None:
    if User.objects.filter(email=registration.email).exists():
        return
    if registration.language == "ar":
        subject = "رمز التحقق من بريدك في Penny"
        intro = "رمز التحقق الخاص بك في Penny هو:"
    else:
        subject = "Your Penny verification code"
        intro = "Your Penny verification code is:"
    try:
        if not send_code_email(registration.email, registration.language, subject, intro, code):
            raise ServiceUnavailable()
    except Exception:
        # Provider exception text may contain private details.
        raise ServiceUnavailable() from None
    with transaction.atomic():
        challenge = lock_verification(registration.email)
        if challenge.generation != generation:
            # Another request superseded this email while the provider call was in flight.
            return
        activate_email_code(challenge, code)


def email_is_taken(email: str) -> bool:
    return User.objects.filter(email=email).exists()


def name_is_taken(display_name: str, owner: User | None = None) -> bool:
    """Ignore letter case; the owner may restyle their own name."""
    others = User.objects.exclude(pk=owner.pk) if owner else User.objects.all()
    return others.filter(display_name__iexact=display_name).exists()


def taken_details(email: str, display_name: str) -> dict[str, list[str]]:
    """Name each sign-up field that already belongs to an account."""
    taken = {}
    if email_is_taken(email):
        taken["email"] = [EMAIL_TAKEN_MESSAGE]
    if name_is_taken(display_name):
        taken["display_name"] = [NAME_TAKEN_MESSAGE]
    return taken


def find_draft(registration_id: str | None) -> Registration | None:
    """Return a sign-up that can still finish; a used or refused one has no password left."""
    if not registration_id:
        return None
    return Registration.objects.filter(pk=registration_id).exclude(password_hash="").first()


def start_registration(data: dict, remote_address: str) -> Registration:
    # Commit counters separately: email failure must not allow unlimited requests.
    # The address limit comes first because the answers below reveal who has an account.
    enforce_request_limit(f"ip:{remote_address}", 20)
    taken = taken_details(data["email"], data["display_name"])
    if taken:
        raise ValidationError(taken)
    enforce_request_limit(f"email:{data['email']}", 3)
    registration = Registration.objects.create(
        email=data["email"],
        display_name=data["display_name"],
        password_hash=make_password(data["password"]),
        language=data["language"],
        timezone=data["timezone"],
    )
    code, generation = prepare_code(registration)
    send_registration_code(registration, code, generation)
    return registration


def resend_code(registration_id: str | None, remote_address: str) -> None:
    enforce_request_limit(f"ip:{remote_address}", 20)
    registration = find_draft(registration_id)
    if registration is None:
        raise ValidationError({"code": [DRAFT_ENDED_MESSAGE]})
    enforce_request_limit(f"email:{registration.email}", 3)
    code, generation = prepare_code(registration)
    send_registration_code(registration, code, generation)


def verify_registration(registration_id: str | None, code: str) -> User:
    registration = find_draft(registration_id)
    if registration is None:
        raise ValidationError({"code": INVALID_CODE_MESSAGE})
    user = None
    failure = [INVALID_CODE_MESSAGE]
    details = (registration.email, registration.display_name)
    with transaction.atomic():
        challenge = lock_verification(registration.email)
        if challenge.registration_id == registration.pk and accepts_email_code(challenge):
            if not check_password(code, challenge.code_hash):
                record_wrong_code(challenge)
            else:
                # Drafts do not reserve a name, so someone else may have verified it first.
                taken = taken_details(*details)
                if not taken:
                    try:
                        with transaction.atomic():
                            user = User.objects.create(
                                email=registration.email,
                                display_name=registration.display_name,
                                password=registration.password_hash,
                                language=registration.language,
                                timezone=registration.timezone,
                                email_verified=True,
                            )
                    except IntegrityError:
                        taken = taken_details(*details)
                failure = next(iter(taken.values()), failure)
                # Code consumption, draft cleanup and user creation commit together.
                consume_email_code(challenge)
                registration.password_hash = ""
                registration.save(update_fields=["password_hash"])
    # Fail outside atomic so wrong-attempt increments remain committed.
    if user is None:
        raise ValidationError({"code": failure})
    return user
