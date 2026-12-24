from django.contrib.auth.password_validation import UserAttributeSimilarityValidator


class PersonalDetailsValidator(UserAttributeSimilarityValidator):
    """Django's own check, with a message that does not expose internal field names."""

    def get_error_message(self) -> str:
        return "Choose a password that is not close to your name or email."
