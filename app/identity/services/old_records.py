"""Clear leftovers during normal sign-ups and sign-ins; the free host cannot run a schedule."""

import logging
from datetime import timedelta

from django.contrib.sessions.models import Session
from django.db import DatabaseError, transaction
from django.db.models import Exists, OuterRef, Q, QuerySet
from django.utils import timezone

from app.identity.models import (
    AccountDeletionChallenge,
    CodeRequestLimit,
    EmailChange,
    EmailVerification,
    PasswordReset,
    Registration,
    TwoFactorLogin,
    TwoFactorSettings,
)

logger = logging.getLogger(__name__)

# Longer than every code, session and request-limit window, so nothing in use is removed.
KEEP_FOR = timedelta(days=1)
# Keeps each sign-in quick; a larger backlog shrinks a little every time.
BATCH_SIZE = 100


def oldest_batch(records: QuerySet, age_field: str) -> QuerySet:
    """Lock a few of the oldest rows, skipping any that another request is using."""
    identifiers = list(
        records.select_for_update(skip_locked=True)
        .order_by(age_field, "pk")
        .values_list("pk", flat=True)[:BATCH_SIZE]
    )
    return records.model.objects.filter(pk__in=identifiers)


def delete_old_records() -> None:
    cutoff = timezone.now() - KEEP_FOR
    old_drafts = Registration.objects.filter(created_at__lte=cutoff)
    old_verifications = EmailVerification.objects.filter(
        Q(registration=None) | Q(registration__in=old_drafts)
    )
    # A draft goes only after its code row, which other requests lock first.
    finished_drafts = old_drafts.filter(
        ~Exists(EmailVerification.objects.filter(registration=OuterRef("pk")))
    )
    for records, age_field in (
        (old_verifications, "expires_at"),
        (finished_drafts, "created_at"),
        (CodeRequestLimit.objects.filter(updated_at__lte=cutoff), "updated_at"),
        (Session.objects.filter(expire_date__lte=cutoff), "expire_date"),
        (TwoFactorLogin.objects.filter(expires_at__lte=cutoff), "expires_at"),
    ):
        with transaction.atomic():
            oldest_batch(records, age_field).delete()


def clear_expired_secrets() -> None:
    now = timezone.now()
    # These rows stay because active requests lock them; only the expired secret is removed.
    for challenge_model in (
        EmailVerification,
        PasswordReset,
        AccountDeletionChallenge,
        EmailChange,
    ):
        expired = challenge_model.objects.filter(expires_at__lte=now).exclude(code_hash="")
        with transaction.atomic():
            oldest_batch(expired, "expires_at").update(code_hash="")
    expired_setups = TwoFactorSettings.objects.filter(pending_expires_at__lte=now)
    with transaction.atomic():
        oldest_batch(expired_setups, "pending_expires_at").update(
            pending_ciphertext="", pending_session_digest="", pending_expires_at=None
        )


def clear_old_records() -> None:
    try:
        delete_old_records()
        clear_expired_secrets()
    except DatabaseError:
        # Tidying must never stop someone from signing in; the next sign-in tries again.
        logger.warning("Old sign-in records could not be cleared this time.")
