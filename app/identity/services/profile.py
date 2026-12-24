"""Changes a signed-in user makes to their own name, password and email."""

import secrets

from django.conf import settings
from django.contrib.auth.hashers import check_password
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.mail import send_mail
from django.db import IntegrityError, transaction
from django.http import HttpRequest
from rest_framework.exceptions import ValidationError

from app.identity.errors import ServiceUnavailable
from app.identity.models import AccountDeletionChallenge, EmailChange, User
from app.identity.services.email_codes import (
    INVALID_CODE_MESSAGE,
    accepts_email_code,
    activate_email_code,
    consume_email_code,
    record_wrong_code,
    restart_challenge,
    send_code_email,
)
from app.identity.services.locks import lock_user
from app.identity.services.password_reset import (
    SAME_PASSWORD_MESSAGE,
    cancel_password_reset,
    lock_password_reset,
)
from app.identity.services.registration import (
    EMAIL_TAKEN_MESSAGE,
    NAME_TAKEN_MESSAGE,
    email_is_taken,
    enforce_request_limit,
    name_is_taken,
)
from app.identity.services.two_factor import (
    enforce_factor_limits,
    renew_current_session,
    require_factor_if_enabled,
)

WRONG_PASSWORD_MESSAGE = "Your current password is incorrect."


def confirm_current_password(user: User, password: str) -> None:
    if not user.check_password(password):
        raise ValidationError({"current_password": [WRONG_PASSWORD_MESSAGE]})


def change_name(user: User, display_name: str) -> User:
    taken = ValidationError({"display_name": [NAME_TAKEN_MESSAGE]})
    try:
        with transaction.atomic():
            current = lock_user(user)
            if name_is_taken(display_name, owner=current):
                raise taken
            current.display_name = display_name
            current.save(update_fields=["display_name"])
    except IntegrityError:
        # Someone else took the name between the check and the save.
        raise taken from None
    return current


def change_password(
    request: HttpRequest,
    current_password: str,
    new_password: str,
    otp: str,
    recovery: bool,
    remote_address: str,
) -> None:
    """Keep this browser signed in and sign out every other one."""
    enforce_factor_limits(request.user.pk, remote_address)
    with transaction.atomic():
        # Finishing a reset locks its row before the user; keep that order here.
        reset = lock_password_reset(request.user)
        user = lock_user(request.user)
        confirm_current_password(user, current_password)
        try:
            validate_password(new_password, user)
        except DjangoValidationError as error:
            raise ValidationError({"new_password": error.messages}) from error
        if user.check_password(new_password):
            raise ValidationError({"new_password": [SAME_PASSWORD_MESSAGE]})
        # Last, because a code works only once and the checks above may refuse the change.
        require_factor_if_enabled(user, otp, recovery)
        user.set_password(new_password)
        user.save(update_fields=["password"])
        # An older reset code must not be able to replace the new password.
        cancel_password_reset(reset)
        renew_current_session(request, user)


def pending_email(user: User) -> str | None:
    """The address still waiting for its code, if that code can still be used."""
    change = EmailChange.objects.filter(user=user).first()
    return change.new_email if change is not None and accepts_email_code(change) else None


def request_email_change(
    user: User,
    email: str,
    current_password: str,
    otp: str,
    recovery: bool,
    remote_address: str,
) -> None:
    enforce_factor_limits(user.pk, remote_address)
    confirm_current_password(user, current_password)
    if email == user.email:
        raise ValidationError({"email": ["This is already your email address."]})
    if email_is_taken(email):
        raise ValidationError({"email": [EMAIL_TAKEN_MESSAGE]})
    with transaction.atomic():
        require_factor_if_enabled(lock_user(user), otp, recovery)
    # The address limit is shared with sign-up, so nobody's inbox can be flooded from here.
    enforce_request_limit(f"email-change:user:{user.pk}", 10)
    enforce_request_limit(f"email:{email}", 3)
    code = f"{secrets.randbelow(1_000_000):06d}"
    with transaction.atomic():
        current = lock_user(user)
        change, _ = EmailChange.objects.get_or_create(user=current)
        # Asking again with another address replaces a mistyped one and its code.
        change.new_email = email
        generation = restart_challenge(change)
    if current.language == "ar":
        subject = "تأكيد بريدك الجديد في Penny"
        intro = "رمز تأكيد بريدك الجديد في Penny هو:"
    else:
        subject = "Confirm your new Penny email"
        intro = "Your code to confirm this email for Penny is:"
    try:
        if not send_code_email(email, current.language, subject, intro, code):
            raise ServiceUnavailable()
    except Exception:
        # Provider exception text may contain private details.
        raise ServiceUnavailable() from None
    with transaction.atomic():
        change = EmailChange.objects.select_for_update().filter(user=current).first()
        if change is not None and change.generation == generation:
            activate_email_code(change, code)


def confirm_email_change(user: User, code: str) -> User:
    old_email = None
    failure = INVALID_CODE_MESSAGE
    with transaction.atomic():
        # The same lock order as change_password.
        reset = lock_password_reset(user)
        current = lock_user(user)
        change = EmailChange.objects.select_for_update().filter(user=current).first()
        if change is not None and accepts_email_code(change):
            if not check_password(code, change.code_hash):
                record_wrong_code(change)
            else:
                consume_email_code(change)
                previous_email = current.email
                try:
                    with transaction.atomic():
                        current.email = change.new_email
                        current.save(update_fields=["email"])
                    old_email = previous_email
                except IntegrityError:
                    failure = EMAIL_TAKEN_MESSAGE
                if old_email is not None:
                    # Codes already sent to the old address must stop working.
                    cancel_password_reset(reset)
                    for deletion in AccountDeletionChallenge.objects.filter(user=current):
                        restart_challenge(deletion)
    # Raise after committing so wrong attempts stay counted.
    if old_email is None:
        raise ValidationError({"code": [failure]})
    notify_old_address(old_email, current.language)
    return current


def cancel_email_change(user: User) -> None:
    with transaction.atomic():
        for change in EmailChange.objects.select_for_update().filter(user=lock_user(user)):
            restart_challenge(change)


def notify_old_address(old_email: str, language: str) -> None:
    if language == "ar":
        subject = "تم تغيير بريدك في Penny"
        body = (
            "تم تغيير البريد الإلكتروني لحسابك في Penny، ولم يعد هذا العنوان يعمل لتسجيل الدخول.\n"
            "إذا لم تكن أنت من غيّره، فقد يكون شخص آخر يعرف كلمة مرورك."
        )
    else:
        subject = "Your Penny email was changed"
        body = (
            "The email for your Penny account was changed. "
            "This address no longer signs in to it.\n"
            "If this was not you, someone else may know your password."
        )
    try:
        send_mail(subject, body, settings.DEFAULT_FROM_EMAIL, [old_email])
    except Exception:
        # The change is already saved; a failed notice must not report it as failed.
        return
