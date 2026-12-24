from django.contrib.auth import logout
from django.http import HttpRequest, JsonResponse
from django.middleware.csrf import get_token
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_GET
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from app.api_helpers import paginated, validated_input
from app.identity.api.serializers import (
    AccountDeletionConfirmSerializer,
    AccountDeletionRequestSerializer,
    CodeSerializer,
    CurrentUserSerializer,
    EmailChangeSerializer,
    LoginSerializer,
    NameChangeSerializer,
    PasswordChangeSerializer,
    PasswordResetCompleteSerializer,
    PasswordResetRequestSerializer,
    RegistrationSerializer,
    SignedInSessionSerializer,
    UserSettingsSerializer,
)
from app.identity.models import SignedInSession, User
from app.identity.permissions import IsVerifiedUser
from app.identity.services.account_deletion import (
    REQUEST_MESSAGE,
    confirm_account_deletion,
    request_account_deletion,
)
from app.identity.services.client_address import client_address
from app.identity.services.email_codes import INVALID_CODE_MESSAGE
from app.identity.services.old_records import clear_old_records
from app.identity.services.password_reset import (
    GENERIC_RESET_MESSAGE,
    complete_password_reset,
    request_password_reset,
    verify_reset_code,
)
from app.identity.services.profile import (
    cancel_email_change,
    change_name,
    change_password,
    confirm_email_change,
    pending_email,
    request_email_change,
)
from app.identity.services.registration import (
    GENERIC_REQUEST_MESSAGE,
    authenticate_user,
    resend_code,
    start_registration,
    verify_registration,
)
from app.identity.services.sessions import revoke_user_sessions, start_user_session
from app.identity.services.two_factor import begin_password_login, pending_login, valid_login
from app.identity.services.user_settings import read_user_settings, save_user_settings
from app.messages import in_page_language


@require_GET
@never_cache
def health(request: HttpRequest) -> JsonResponse:
    return JsonResponse({"status": "ok", "service": "penny-api"})


@require_GET
@never_cache
def csrf_token(request: HttpRequest) -> JsonResponse:
    return JsonResponse({"csrf_token": get_token(request)})


def csrf_failure(request: HttpRequest, reason: str = "") -> JsonResponse:
    response = JsonResponse(
        in_page_language({"detail": "Refresh the page and try again."}), status=403
    )
    response["Cache-Control"] = "no-store"
    return response


@method_decorator([csrf_protect, never_cache], name="dispatch")
class ProtectedAPIView(APIView):
    """Explicit CSRF protection also applies to anonymous registration/verification."""


class RegisterView(ProtectedAPIView):
    permission_classes = [AllowAny]

    def post(self, request: Request) -> Response:
        values = validated_input(RegistrationSerializer, request.data)
        registration = start_registration(values, client_address(request))
        request.session["registration_id"] = str(registration.pk)
        clear_old_records()
        return Response({"detail": GENERIC_REQUEST_MESSAGE}, status=202)


class ResendCodeView(ProtectedAPIView):
    permission_classes = [AllowAny]

    def post(self, request: Request) -> Response:
        resend_code(request.session.get("registration_id"), client_address(request))
        return Response({"detail": GENERIC_REQUEST_MESSAGE}, status=202)


class VerifyEmailView(ProtectedAPIView):
    permission_classes = [AllowAny]

    def post(self, request: Request) -> Response:
        values = validated_input(CodeSerializer, request.data)
        user = verify_registration(request.session.get("registration_id"), values["code"])
        request.session.pop("registration_id", None)
        start_user_session(request._request, user)
        return Response(CurrentUserSerializer(user).data)


class CurrentUserView(ProtectedAPIView):
    def get(self, request: Request) -> Response:
        return Response(CurrentUserSerializer(request.user).data)


class SessionStateView(ProtectedAPIView):
    permission_classes = [AllowAny]

    def get(self, request: Request) -> Response:
        # A guest is a normal startup state; private identity still requires verification.
        if IsVerifiedUser().has_permission(request, self):
            return Response(
                {"user": CurrentUserSerializer(request.user).data, "two_factor_pending": False}
            )
        challenge = pending_login(request._request)
        return Response(
            {
                "user": None,
                "two_factor_pending": bool(challenge and valid_login(challenge, challenge.user)),
            }
        )


class UserSettingsView(ProtectedAPIView):
    def get(self, request: Request) -> Response:
        return Response(UserSettingsSerializer(read_user_settings(request.user)).data)

    def post(self, request: Request) -> Response:
        values = validated_input(UserSettingsSerializer, request.data)
        return Response(UserSettingsSerializer(save_user_settings(request.user, values)).data)


class LoginView(ProtectedAPIView):
    permission_classes = [AllowAny]

    def post(self, request: Request) -> Response:
        values = validated_input(LoginSerializer, request.data)
        user = authenticate_user(**values, remote_address=client_address(request))
        clear_old_records()
        request.session.pop("registration_id", None)
        if begin_password_login(request._request, user):
            return Response({"two_factor_required": True}, status=202)
        return Response(CurrentUserSerializer(user).data)


class LogoutView(ProtectedAPIView):
    def post(self, request: Request) -> Response:
        logout(request._request)
        return Response(status=204)


class SessionListView(ProtectedAPIView):
    def get(self, request: Request) -> Response:
        generation = User.objects.values_list("session_generation", flat=True).get(
            pk=request.user.pk
        )
        sessions = SignedInSession.objects.filter(
            user=request.user, generation=generation, session__expire_date__gt=timezone.now()
        ).order_by("-last_active_at", "session_id")
        return paginated(sessions, SignedInSessionSerializer, request)


class LogoutAllView(ProtectedAPIView):
    def post(self, request: Request) -> Response:
        revoke_user_sessions(request.user)
        logout(request._request)
        return Response(status=204)


class NameChangeView(ProtectedAPIView):
    def post(self, request: Request) -> Response:
        values = validated_input(NameChangeSerializer, request.data)
        user = change_name(request.user, values["display_name"])
        return Response(CurrentUserSerializer(user).data)


class PasswordChangeView(ProtectedAPIView):
    def post(self, request: Request) -> Response:
        values = validated_input(PasswordChangeSerializer, request.data)
        change_password(request._request, **values, remote_address=client_address(request))
        return Response(status=204)


class EmailChangeView(ProtectedAPIView):
    def get(self, request: Request) -> Response:
        return Response({"pending_email": pending_email(request.user)})

    def post(self, request: Request) -> Response:
        values = validated_input(EmailChangeSerializer, request.data)
        request_email_change(request.user, **values, remote_address=client_address(request))
        return Response({"pending_email": values["email"]}, status=202)


class EmailChangeConfirmView(ProtectedAPIView):
    def post(self, request: Request) -> Response:
        values = validated_input(CodeSerializer, request.data)
        user = confirm_email_change(request.user, values["code"])
        return Response(CurrentUserSerializer(user).data)


class EmailChangeCancelView(ProtectedAPIView):
    def post(self, request: Request) -> Response:
        cancel_email_change(request.user)
        return Response(status=204)


class AccountDeletionRequestView(ProtectedAPIView):
    def post(self, request: Request) -> Response:
        values = validated_input(AccountDeletionRequestSerializer, request.data)
        request_account_deletion(request.user, **values, remote_address=client_address(request))
        return Response({"detail": REQUEST_MESSAGE}, status=202)


class AccountDeletionConfirmView(ProtectedAPIView):
    def post(self, request: Request) -> Response:
        values = validated_input(AccountDeletionConfirmSerializer, request.data)
        confirm_account_deletion(request.user, values["code"])
        logout(request._request)
        return Response(status=204)


class PasswordResetRequestView(ProtectedAPIView):
    permission_classes = [AllowAny]

    def post(self, request: Request) -> Response:
        values = validated_input(PasswordResetRequestSerializer, request.data)
        generation = request_password_reset(values["email"], client_address(request))
        request.session["password_reset_generation"] = generation
        request.session.pop("password_reset_verified", None)
        return Response({"detail": GENERIC_RESET_MESSAGE}, status=202)


class PasswordResetVerifyView(ProtectedAPIView):
    permission_classes = [AllowAny]

    def post(self, request: Request) -> Response:
        values = validated_input(CodeSerializer, request.data)
        verify_reset_code(request.session.get("password_reset_generation"), values["code"])
        request.session.cycle_key()
        request.session["password_reset_verified"] = True
        return Response(status=204)


class PasswordResetCompleteView(ProtectedAPIView):
    permission_classes = [AllowAny]

    def post(self, request: Request) -> Response:
        values = validated_input(PasswordResetCompleteSerializer, request.data)
        if not request.session.get("password_reset_verified"):
            raise ValidationError({"code": INVALID_CODE_MESSAGE})
        complete_password_reset(
            request.session.get("password_reset_generation"), values["password"]
        )
        logout(request._request)
        return Response(status=204)
