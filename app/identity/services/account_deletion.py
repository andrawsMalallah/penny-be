"""Email-confirmed, atomic removal of one user's Penny account and data."""

import secrets

from django.contrib.auth.hashers import check_password
from django.contrib.sessions.models import Session
from django.db import transaction
from rest_framework.exceptions import ValidationError

from app.finance.models import (
    Account,
    Debt,
    MoneyTransaction,
    OpeningBalance,
    RecurringSchedule,
)
from app.identity.errors import ServiceUnavailable
from app.identity.models import (
    AccountDeletionChallenge,
    EmailVerification,
    Registration,
    SignedInSession,
    User,
    UserSettings,
)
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
from app.identity.services.profile import confirm_current_password
from app.identity.services.registration import enforce_request_limit
from app.identity.services.two_factor import enforce_factor_limits, require_factor_if_enabled

REQUEST_MESSAGE = "A confirmation code has been sent to your email address."


def request_account_deletion(
    user: User, current_password: str, otp: str, recovery: bool, remote_address: str
) -> None:
    """Email the deletion code, but only to someone who can prove they own the account."""
    enforce_factor_limits(user.pk, remote_address)
    confirm_current_password(user, current_password)
    with transaction.atomic():
        require_factor_if_enabled(lock_user(user), otp, recovery)
    enforce_request_limit(f"delete:ip:{remote_address}", 20)
    enforce_request_limit(f"delete:user:{user.pk}", 3)
    code = f"{secrets.randbelow(1_000_000):06d}"
    with transaction.atomic():
        current = lock_user(user)
        challenge, _ = AccountDeletionChallenge.objects.get_or_create(user=current)
        generation = restart_challenge(challenge)

    if current.language == "ar":
        subject = "تأكيد حذف حساب Penny"
        intro = "رمز تأكيد حذف حساب Penny هو:"
    else:
        subject = "Confirm your Penny account deletion"
        intro = "Your Penny account deletion code is:"
    try:
        if not send_code_email(current.email, current.language, subject, intro, code):
            raise ServiceUnavailable()
    except Exception:
        raise ServiceUnavailable() from None

    with transaction.atomic():
        challenge = (
            AccountDeletionChallenge.objects.select_for_update().filter(user=current).first()
        )
        if challenge is not None and challenge.generation == generation:
            activate_email_code(challenge, code)


def confirm_account_deletion(user: User, code: str) -> None:
    deleted = False
    with transaction.atomic():
        current = lock_user(user)
        challenge = (
            AccountDeletionChallenge.objects.select_for_update().filter(user=current).first()
        )
        if challenge is not None and accepts_email_code(challenge):
            if check_password(code, challenge.code_hash):
                consume_email_code(challenge)
                # Protected finance references require this order. Every queryset is
                # owned by the locked user and commits or rolls back as one unit.
                RecurringSchedule.objects.filter(user=current).delete()
                MoneyTransaction.objects.filter(user=current).delete()
                Debt.objects.filter(user=current).delete()
                owned_accounts = Account.objects.filter(user=current)
                OpeningBalance.objects.filter(account__in=owned_accounts).delete()
                UserSettings.objects.filter(user=current).delete()
                owned_accounts.delete()
                Session.objects.filter(
                    session_key__in=SignedInSession.objects.filter(user=current).values(
                        "session_id"
                    )
                ).delete()
                EmailVerification.objects.filter(email=current.email).delete()
                Registration.objects.filter(email=current.email).delete()
                current.delete()
                deleted = True
            else:
                record_wrong_code(challenge)
    # Commit failed-attempt state before returning the validation error.
    if not deleted:
        raise ValidationError({"code": INVALID_CODE_MESSAGE})
