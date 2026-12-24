"""Account-scoped revocation without changing passwords or inventing session tokens."""

from collections.abc import Callable

from django.contrib.auth import HASH_SESSION_KEY, login, logout
from django.contrib.sessions.models import Session
from django.db import transaction
from django.http import HttpRequest, HttpResponse
from django.utils import timezone
from django.utils.crypto import constant_time_compare

from app.identity.errors import InvalidCredentials
from app.identity.models import SignedInSession, TwoFactorSettings, User
from app.identity.services.locks import lock_user

GENERATION_KEY = "penny_session_generation"
UNKNOWN_BROWSER = "Unknown browser"
UNKNOWN_DEVICE = "Unknown device"


def device_details(user_agent: str) -> tuple[str, str]:
    # Keep only conservative labels, never the raw, client-controlled header or IP.
    user_agent = user_agent[:1024]
    browser = UNKNOWN_BROWSER
    for marker, label in [
        ("Edg", "Edge"),
        ("OPR/", "Opera"),
        ("Firefox/", "Firefox"),
        ("FxiOS/", "Firefox"),
        ("Chrome/", "Chrome"),
        ("CriOS/", "Chrome"),
        ("Safari/", "Safari"),
    ]:
        if marker in user_agent:
            browser = label
            break
    device = UNKNOWN_DEVICE
    for marker, label in [
        ("iPad", "iPad"),
        ("iPhone", "iPhone"),
        ("Android", "Android"),
        ("Windows", "Windows"),
        ("Macintosh", "Mac"),
        ("Linux", "Linux"),
    ]:
        if marker in user_agent:
            device = label
            break
    return browser, device


def start_user_session(
    request: HttpRequest, user: User, *, two_factor_verified: bool = False
) -> None:
    with transaction.atomic():
        current = lock_user(user)
        # Authentication may have begun just before a concurrent password reset.
        if current.password != user.password or not current.is_active or not current.email_verified:
            raise InvalidCredentials()
        if (
            not two_factor_verified
            and TwoFactorSettings.objects.filter(user=current, enabled=True).exists()
        ):
            raise InvalidCredentials()
        login(request, current, backend="django.contrib.auth.backends.ModelBackend")
        request.session[GENERATION_KEY] = current.session_generation
        request.session.save()
        browser, device = device_details(request.META.get("HTTP_USER_AGENT", ""))
        now = timezone.now()
        SignedInSession.objects.update_or_create(
            session_id=request.session.session_key,
            defaults={
                "user": current,
                "generation": current.session_generation,
                "browser": browser,
                "device": device,
                "signed_in_at": now,
                "last_active_at": now,
            },
        )


def revoke_user_sessions(user: User) -> None:
    with transaction.atomic():
        current = lock_user(user)
        current.session_generation += 1
        current.save(update_fields=["session_generation"])
        # The generation also rejects legacy/untracked and concurrently saved sessions.
        Session.objects.filter(
            session_key__in=SignedInSession.objects.filter(user=current).values("session_id")
        ).delete()


def session_is_valid(request: HttpRequest, user: User) -> bool:
    return (
        user.is_active
        and user.email_verified
        and request.session.get(GENERATION_KEY, 0) == user.session_generation
        and constant_time_compare(
            request.session.get(HASH_SESSION_KEY, ""), user.get_session_auth_hash()
        )
    )


def record_activity(request: HttpRequest, user: User) -> bool:
    """Refresh this session's details; False if it was signed out while the request waited."""
    browser, device = device_details(request.META.get("HTTP_USER_AGENT", ""))
    session_key = request.session.session_key
    now = timezone.now()
    # Sign-out deletes the details row and then the session, without taking the user lock.
    # Locking in that same order makes this request wait for it instead of deadlocking.
    record = SignedInSession.objects.select_for_update().filter(pk=session_key).first()
    if record is None:
        if Session.objects.select_for_update().filter(pk=session_key).first() is None:
            return False
        # Legacy sessions are enrolled without inventing a sign-in time.
        SignedInSession.objects.create(
            session_id=session_key,
            user=user,
            generation=user.session_generation,
            browser=browser,
            device=device,
            last_active_at=now,
        )
        return True
    # Browser updates/emulation changes must not leave stale descriptions.
    # Missing or unrecognized headers must not erase known labels.
    record.last_active_at = now
    if browser != UNKNOWN_BROWSER:
        record.browser = browser
    if device != UNKNOWN_DEVICE:
        record.device = device
    record.save(update_fields=["last_active_at", "browser", "device"])
    return True


class SessionActivityMiddleware:
    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        if request.user.is_authenticated:
            with transaction.atomic():
                # The account itself may have been deleted while this request was in flight.
                current = User.objects.select_for_update().filter(pk=request.user.pk).first()
                if (
                    current is not None
                    and session_is_valid(request, current)
                    and record_activity(request, current)
                ):
                    request.user = current
                else:
                    logout(request)
        return self.get_response(request)
