from urllib.parse import urlsplit

from django.db import transaction
from rest_framework import serializers
from rest_framework.pagination import PageNumberPagination
from rest_framework.request import Request
from rest_framework.response import Response

import app.finance.services.analytics as analytics
from app.api_helpers import TimezoneField, validated_input
from app.finance.api.serializers import StrictSerializer
from app.identity.api.views import ProtectedAPIView
from app.identity.services.locks import lock_user


class ReportInputSerializer(StrictSerializer):
    period = serializers.ChoiceField(
        choices=["this_month", "previous_month", "this_year", "custom"], default="this_month"
    )
    timezone = TimezoneField()
    start = serializers.DateField(required=False, input_formats=["%Y-%m-%d"])
    end = serializers.DateField(required=False, input_formats=["%Y-%m-%d"])

    def validate(self, attrs: dict) -> dict:
        if attrs["period"] != "custom" and ("start" in attrs or "end" in attrs):
            raise serializers.ValidationError(
                {"period": ["Dates are only used for custom ranges."]}
            )
        return attrs


class BreakdownInputSerializer(ReportInputSerializer):
    page = serializers.IntegerField(min_value=1, required=False)


class AnalyticsView(ProtectedAPIView):
    @transaction.atomic
    def get(self, request: Request) -> Response:
        values = validated_input(ReportInputSerializer, request.query_params)
        period = analytics.report_period(values)
        # The summary takes the user lock, which then covers the breakdowns below too.
        report = analytics.summary(request.user, period)
        report["breakdowns"] = {}
        for section in ("accounts", "groups", "categories", "people"):
            paginator = PageNumberPagination()
            rows = paginator.paginate_queryset(
                analytics.breakdown(request.user, section, period), request
            )
            data = paginator.get_paginated_response(
                [analytics.breakdown_row(row) for row in rows]
            ).data
            # Pagination is followed through section endpoints, never the summary URL.
            base = request.build_absolute_uri(f"/api/v1/analytics/{section}/")
            for link in ("next", "previous"):
                data[link] = f"{base}?{urlsplit(data[link]).query}" if data[link] else None
            report["breakdowns"][section] = data
        return Response(report)


class AnalyticsBreakdownView(ProtectedAPIView):
    @transaction.atomic
    def get(self, request: Request, section: str) -> Response:
        values = validated_input(BreakdownInputSerializer, request.query_params)
        period = analytics.report_period(values)
        lock_user(request.user)
        paginator = PageNumberPagination()
        rows = paginator.paginate_queryset(
            analytics.breakdown(request.user, section, period), request
        )
        return paginator.get_paginated_response([analytics.breakdown_row(row) for row in rows])
