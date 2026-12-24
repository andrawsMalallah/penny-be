from django.contrib.auth import logout
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response

from app.api_helpers import validated_input
from app.identity.api.serializers import (
    CurrentUserSerializer,
    FactorManagementSerializer,
    FactorProofSerializer,
    PasswordConfirmationSerializer,
)
from app.identity.api.views import ProtectedAPIView
from app.identity.models import TwoFactorSettings
from app.identity.services.client_address import client_address
from app.identity.services.two_factor import (
    begin_setup,
    cancel_setup,
    enable_two_factor,
    enforce_factor_limits,
    finish_login,
    invalid_factor,
    manage_two_factor,
    pending_login,
    valid_login,
)


class FactorStatusView(ProtectedAPIView):
    def get(self, request: Request) -> Response:
        record = TwoFactorSettings.objects.filter(user=request.user).first()
        return Response(
            {
                "enabled": bool(record and record.enabled),
                "recovery_remaining": len(record.recovery_hashes)
                if record and record.enabled
                else 0,
            }
        )


class FactorLoginView(ProtectedAPIView):
    permission_classes = [AllowAny]

    def get(self, request: Request) -> Response:
        challenge = pending_login(request._request)
        pending = bool(challenge and valid_login(challenge, challenge.user))
        return Response({"pending": pending})

    def post(self, request: Request) -> Response:
        values = validated_input(FactorProofSerializer, request.data)
        user = finish_login(
            request._request,
            values["otp"],
            values["recovery"],
            client_address(request),
        )
        return Response(CurrentUserSerializer(user).data)


class FactorLoginCancelView(ProtectedAPIView):
    permission_classes = [AllowAny]

    def post(self, request: Request) -> Response:
        logout(request._request)
        return Response(status=204)


class FactorSetupView(ProtectedAPIView):
    def post(self, request: Request) -> Response:
        values = validated_input(PasswordConfirmationSerializer, request.data)
        enforce_factor_limits(request.user.pk, client_address(request))
        return Response(begin_setup(request._request, values["password"]))


class FactorSetupCancelView(ProtectedAPIView):
    def post(self, request: Request) -> Response:
        cancel_setup(request._request)
        return Response(status=204)


class FactorEnableView(ProtectedAPIView):
    def post(self, request: Request) -> Response:
        values = validated_input(FactorProofSerializer, request.data)
        enforce_factor_limits(request.user.pk, client_address(request))
        if values["recovery"]:
            raise invalid_factor()
        codes = enable_two_factor(request._request, values["otp"])
        return Response({"recovery_codes": codes})


class FactorManageView(ProtectedAPIView):
    disable = False

    def post(self, request: Request) -> Response:
        values = validated_input(FactorManagementSerializer, request.data)
        enforce_factor_limits(request.user.pk, client_address(request))
        codes = manage_two_factor(
            request._request,
            values["password"],
            values["otp"],
            values["recovery"],
            disable=self.disable,
        )
        return Response(status=204) if self.disable else Response({"recovery_codes": codes})


class FactorDisableView(FactorManageView):
    disable = True
