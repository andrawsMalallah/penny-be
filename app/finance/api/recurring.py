from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.request import Request
from rest_framework.response import Response

import app.finance.services.recurring as recurring
from app.api_helpers import (
    RecordNameField,
    SearchField,
    TimezoneField,
    paginated,
    validated_input,
)
from app.finance.api.serializers import (
    MoneyField,
    StrictSerializer,
    TransactionInputSerializer,
)
from app.finance.models import Currency, RecurringFrequency, RecurringSchedule, RecurringState
from app.finance.services.categories import category_name_contains
from app.identity.api.views import ProtectedAPIView
from app.identity.services.locks import lock_user

# Overview lists this many; the Recurring page has the rest.
WAITING_PLANS_SHOWN = 5


class ZoneSerializer(StrictSerializer):
    timezone = TimezoneField()


class ScheduleInputSerializer(ZoneSerializer):
    name = RecordNameField()
    kind = serializers.ChoiceField(choices=["income", "expense"])
    account = serializers.IntegerField(min_value=1)
    category = serializers.IntegerField(min_value=1, allow_null=True)
    currency = serializers.ChoiceField(choices=Currency.choices)
    amount = MoneyField()
    note = serializers.CharField(max_length=500, allow_blank=True)
    frequency = serializers.ChoiceField(choices=RecurringFrequency.choices)
    start_date = serializers.DateField(input_formats=["%Y-%m-%d"])
    end_date = serializers.DateField(input_formats=["%Y-%m-%d"], allow_null=True)

    def validate(self, attrs: dict) -> dict:
        if attrs["amount"] <= 0:
            raise serializers.ValidationError({"amount": ["Enter a positive amount."]})
        if (attrs["kind"] == "expense") != (attrs["category"] is not None):
            raise serializers.ValidationError({"category": ["Only expenses require a category."]})
        if attrs["end_date"] and attrs["end_date"] < attrs["start_date"]:
            raise serializers.ValidationError({"end_date": ["End on or after the start date."]})
        return attrs


class ScheduleCreateSerializer(ScheduleInputSerializer):
    request_id = serializers.UUIDField()


class ScheduleUpdateSerializer(ScheduleInputSerializer):
    version = serializers.IntegerField(min_value=1)


class ScheduleStateSerializer(ZoneSerializer):
    version = serializers.IntegerField(min_value=1)
    state = serializers.ChoiceField(choices=RecurringState.choices)


class ScheduleDeleteSerializer(StrictSerializer):
    version = serializers.IntegerField(min_value=1)


class ScheduleQuerySerializer(StrictSerializer):
    page = serializers.IntegerField(min_value=1, required=False)
    timezone = TimezoneField(required=False)
    state = serializers.ChoiceField(choices=[*RecurringState.values, "all"], default="all")
    account = serializers.IntegerField(min_value=1, required=False)
    category = serializers.IntegerField(min_value=1, required=False)
    search = SearchField()
    account_search = SearchField()
    category_search = SearchField()
    kind = serializers.ChoiceField(choices=["income", "expense"], required=False)
    currency = serializers.ChoiceField(choices=Currency.choices, required=False)
    frequency = serializers.ChoiceField(choices=RecurringFrequency.choices, required=False)


class PendingQuerySerializer(ZoneSerializer):
    after = serializers.DateField(input_formats=["%Y-%m-%d"], required=False)


class OccurrenceSerializer(ZoneSerializer):
    version = serializers.IntegerField(min_value=1)
    scheduled_date = serializers.DateField(input_formats=["%Y-%m-%d"])


class ConfirmSerializer(OccurrenceSerializer):
    transaction = TransactionInputSerializer()


class ScheduleSerializer(serializers.ModelSerializer):
    account_name = serializers.CharField(source="account.name")
    account_archived = serializers.BooleanField(source="account.archived")
    opening_date = serializers.DateField(source="account.opening.effective_date")
    category_name_en = serializers.CharField(source="category.name_en", default="")
    category_name_ar = serializers.CharField(source="category.name_ar", default="")
    category_icon = serializers.CharField(source="category.icon", default="")
    category_archived = serializers.BooleanField(source="category.archived", default=False)

    class Meta:
        model = RecurringSchedule
        fields = [
            "id",
            "name",
            "kind",
            "account",
            "account_name",
            "account_archived",
            "opening_date",
            "category",
            "category_name_en",
            "category_name_ar",
            "category_icon",
            "category_archived",
            "currency",
            "amount",
            "note",
            "frequency",
            "start_date",
            "end_date",
            "state",
            "version",
        ]
        read_only_fields = fields


class WaitingPlanSerializer(ScheduleSerializer):
    """For plans from mark_waiting."""

    waiting_count = serializers.IntegerField()
    waiting_since = serializers.DateField(allow_null=True)

    class Meta(ScheduleSerializer.Meta):
        fields = [*ScheduleSerializer.Meta.fields, "waiting_count", "waiting_since"]
        read_only_fields = fields


class ScheduleListView(ProtectedAPIView):
    def get(self, request: Request) -> Response:
        filters = validated_input(ScheduleQuerySerializer, request.query_params)
        queryset = recurring.schedules_for(request.user)
        if filters["state"] != "all":
            queryset = queryset.filter(state=filters["state"])
        if filters.get("search"):
            queryset = queryset.filter(name__icontains=filters["search"])
        if filters.get("account_search"):
            queryset = queryset.filter(account__name__icontains=filters["account_search"])
        if filters.get("category_search"):
            queryset = queryset.filter(
                category_name_contains(filters["category_search"], prefix="category__")
            )
        for field in ("account", "category", "kind", "currency", "frequency"):
            if field in filters:
                queryset = queryset.filter(**{field: filters[field]})
        today = recurring.today_in(filters.get("timezone", request.user.timezone))
        return paginated(
            recurring.most_waiting_first(queryset, today), WaitingPlanSerializer, request
        )

    def post(self, request: Request) -> Response:
        values = validated_input(ScheduleCreateSerializer, request.data)
        schedule, created = recurring.save_schedule(request.user, values)
        return Response(ScheduleSerializer(schedule).data, status=201 if created else 200)


class ScheduleDetailView(ProtectedAPIView):
    def get(self, request: Request, pk: int) -> Response:
        return Response(
            ScheduleSerializer(get_object_or_404(recurring.schedules_for(request.user), pk=pk)).data
        )

    def post(self, request: Request, pk: int) -> Response:
        values = validated_input(ScheduleUpdateSerializer, request.data)
        schedule, _ = recurring.save_schedule(request.user, values, pk)
        return Response(ScheduleSerializer(schedule).data)


class ScheduleDeleteView(ProtectedAPIView):
    def post(self, request: Request, pk: int) -> Response:
        values = validated_input(ScheduleDeleteSerializer, request.data)
        recurring.delete_stopped_schedule(request.user, pk, values["version"])
        return Response(status=204)


class ScheduleStateView(ProtectedAPIView):
    def post(self, request: Request, pk: int) -> Response:
        values = validated_input(ScheduleStateSerializer, request.data)
        return Response(ScheduleSerializer(recurring.change_state(request.user, pk, values)).data)


class PendingView(ProtectedAPIView):
    @transaction.atomic
    def get(self, request: Request, pk: int) -> Response:
        values = validated_input(PendingQuerySerializer, request.query_params)
        lock_user(request.user)
        schedule = get_object_or_404(recurring.schedules_for(request.user), pk=pk)
        today = recurring.today_in(values["timezone"])
        return Response(
            {
                "schedule": ScheduleSerializer(schedule).data,
                "today": today.isoformat(),
                **recurring.pending(schedule, today, values.get("after")),
            }
        )


class WaitingPlansView(ProtectedAPIView):
    def get(self, request: Request) -> Response:
        values = validated_input(ZoneSerializer, request.query_params)
        plans = recurring.waiting_plans(request.user, recurring.today_in(values["timezone"]))
        shown = WaitingPlanSerializer(plans[:WAITING_PLANS_SHOWN], many=True).data
        return Response({"count": len(plans), "results": shown})


class ResolveView(ProtectedAPIView):
    def post(self, request: Request, pk: int, skip: bool = False) -> Response:
        values = validated_input(OccurrenceSerializer if skip else ConfirmSerializer, request.data)
        outcome = recurring.resolve(request.user, pk, values, skip)
        return Response(
            {
                "scheduled_date": outcome.scheduled_date.isoformat(),
                "skipped": outcome.skipped,
                "transaction": outcome.transaction_id,
            }
        )


class UndoSkipView(ProtectedAPIView):
    def post(self, request: Request, pk: int) -> Response:
        values = validated_input(OccurrenceSerializer, request.data)
        return Response(ScheduleSerializer(recurring.undo_skip(request.user, pk, values)).data)
