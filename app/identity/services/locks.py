"""The per-user lock shared by every finance, settings and session change."""

from app.identity.models import User


def lock_user(user: User) -> User:
    """Lock and reload the user's row until the surrounding transaction ends."""
    return User.objects.select_for_update().get(pk=user.pk)
