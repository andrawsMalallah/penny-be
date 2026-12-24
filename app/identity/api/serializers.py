import re
import unicodedata
from decimal import Decimal

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from app.api_helpers import TimezoneField, is_invisible
from app.identity.models import SignedInSession, User


class DisplayNameField(serializers.CharField):
    """Store one spelling per visible name, so a lookalike cannot pass the unique-name rule."""

    default_error_messages = {"unreadable": "Use at least one letter or number."}

    def __init__(self, **kwargs: object) -> None:
        super().__init__(max_length=100, **kwargs)

    def to_internal_value(self, data: object) -> str:
        # NFKC joins letters typed in parts and turns wide or styled letters into plain ones.
        typed = unicodedata.normalize("NFKC", super().to_internal_value(data))
        visible = "".join(character for character in typed if not is_invisible(character))
        name = " ".join(unicodedata.normalize("NFKC", visible).split())
        if not any(character.isalnum() for character in name):
            self.fail("unreadable")
        return name


class LowercaseEmailField(serializers.EmailField):
    """Accounts are matched by lowercase address."""

    def __init__(self, **kwargs: object) -> None:
        super().__init__(max_length=254, **kwargs)

    def to_internal_value(self, data: object) -> str:
        return super().to_internal_value(data).lower()


class PasswordField(serializers.CharField):
    def __init__(self, **kwargs: object) -> None:
        super().__init__(write_only=True, max_length=256, trim_whitespace=False, **kwargs)


class RegistrationSerializer(serializers.Serializer):
    display_name = DisplayNameField()
    email = LowercaseEmailField()
    password = PasswordField()
    language = serializers.ChoiceField(choices=["en", "ar"])
    timezone = TimezoneField()

    def validate(self, attributes: dict) -> dict:
        candidate = User(email=attributes["email"], display_name=attributes["display_name"])
        try:
            validate_password(attributes["password"], candidate)
        except DjangoValidationError as error:
            raise serializers.ValidationError({"password": error.messages}) from error
        return attributes


class CodeSerializer(serializers.Serializer):
    code = serializers.RegexField(r"\A[0-9]{6}\Z", trim_whitespace=False, write_only=True)


class AccountDeletionConfirmSerializer(CodeSerializer):
    confirmation = serializers.BooleanField()

    def validate_confirmation(self, value: bool) -> bool:
        if not value:
            raise serializers.ValidationError("Confirm permanent account deletion.")
        return value


class UserSettingsSerializer(serializers.Serializer):
    default_account = serializers.IntegerField(min_value=1, allow_null=True, required=False)
    language = serializers.ChoiceField(choices=["en", "ar"])
    default_currency = serializers.ChoiceField(choices=["", "IQD", "USD"], allow_blank=True)
    exchange_rate = serializers.DecimalField(
        max_digits=18,
        decimal_places=6,
        min_value=Decimal("0.000001"),
        allow_null=True,
        coerce_to_string=True,
    )

    def to_internal_value(self, data: object) -> dict:
        if isinstance(data, dict):
            unknown = set(data) - set(self.fields)
            if unknown:
                raise serializers.ValidationError({"detail": "Unsupported settings field."})
            # Rates cross the JSON boundary as decimal strings, never floating-point values.
            rate = data.get("exchange_rate")
            if rate is not None and not isinstance(rate, str):
                raise serializers.ValidationError({"exchange_rate": "Use a decimal string."})
        return super().to_internal_value(data)


class LoginSerializer(serializers.Serializer):
    email = LowercaseEmailField()
    password = PasswordField()


class PasswordResetRequestSerializer(serializers.Serializer):
    email = LowercaseEmailField()


class PasswordResetCompleteSerializer(serializers.Serializer):
    password = PasswordField()


class NameChangeSerializer(serializers.Serializer):
    display_name = DisplayNameField()


class CurrentUserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ["id", "email", "display_name", "email_verified", "language", "timezone"]
        read_only_fields = fields


class SignedInSessionSerializer(serializers.ModelSerializer):
    is_current = serializers.SerializerMethodField()

    class Meta:
        model = SignedInSession
        fields = ["browser", "device", "signed_in_at", "last_active_at", "is_current"]
        read_only_fields = fields

    def get_is_current(self, instance: SignedInSession) -> bool:
        return instance.session_id == self.context["request"].session.session_key


class PasswordConfirmationSerializer(serializers.Serializer):
    password = PasswordField()


class FactorProofSerializer(serializers.Serializer):
    otp = serializers.CharField(write_only=True, max_length=32, trim_whitespace=True)
    recovery = serializers.BooleanField(default=False)

    def validate(self, attributes: dict) -> dict:
        code = attributes["otp"]
        if attributes["recovery"]:
            code = code.lower().replace("-", "").replace(" ", "")
        pattern = r"[a-f0-9]{16}" if attributes["recovery"] else r"[0-9]{6}"
        if re.fullmatch(pattern, code) is None:
            raise serializers.ValidationError({"otp": ["Enter a valid security code."]})
        attributes["otp"] = code
        return attributes


class OptionalFactorProofSerializer(FactorProofSerializer):
    """The service refuses a missing code when the account uses two-factor."""

    otp = serializers.CharField(
        write_only=True, max_length=32, trim_whitespace=True, allow_blank=True, default=""
    )

    def validate(self, attributes: dict) -> dict:
        return super().validate(attributes) if attributes["otp"] else attributes


class PasswordChangeSerializer(OptionalFactorProofSerializer):
    current_password = PasswordField()
    new_password = PasswordField()


class AccountDeletionRequestSerializer(OptionalFactorProofSerializer):
    current_password = PasswordField()


class EmailChangeSerializer(OptionalFactorProofSerializer):
    email = LowercaseEmailField()
    current_password = PasswordField()


class FactorManagementSerializer(FactorProofSerializer):
    password = PasswordField()
