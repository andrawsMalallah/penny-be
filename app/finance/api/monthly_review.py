from rest_framework import serializers
from rest_framework.request import Request
from rest_framework.response import Response

from app.api_helpers import TimezoneField, validated_input
from app.finance.api.serializers import MonthField, StrictSerializer
from app.finance.services.monthly_review import monthly_period, monthly_review
from app.identity.api.views import ProtectedAPIView


class MonthlyReviewInputSerializer(StrictSerializer):
    month = MonthField()
    timezone = TimezoneField()
    page = serializers.IntegerField(min_value=1, default=1)


class MonthlyReviewView(ProtectedAPIView):
    def get(self, request: Request) -> Response:
        values = validated_input(MonthlyReviewInputSerializer, request.query_params)
        period = monthly_period(values["month"], values["timezone"])
        return Response(monthly_review(request.user, period, values["page"]))
