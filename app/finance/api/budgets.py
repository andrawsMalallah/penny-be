from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.pagination import PageNumberPagination
from rest_framework.request import Request
from rest_framework.response import Response

import app.finance.services.budgets as budgets
from app.api_helpers import SearchField, validated_input
from app.finance.api.serializers import MonthField, StrictSerializer, TargetMoneyField
from app.finance.services.categories import category_name_contains
from app.identity.api.views import ProtectedAPIView
from app.identity.services.locks import lock_user


class BudgetQuerySerializer(StrictSerializer):
    month = MonthField()
    page = serializers.IntegerField(min_value=1, required=False)
    category = serializers.IntegerField(min_value=1, required=False)
    category_search = SearchField()


class BudgetInputSerializer(StrictSerializer):
    month = MonthField()
    version = serializers.IntegerField(min_value=0)
    scope = serializers.ChoiceField(choices=["month", "future"])
    limit_iqd = TargetMoneyField(allow_null=True)
    limit_usd = TargetMoneyField(allow_null=True)

    def validate(self, attrs: dict) -> dict:
        for field in ("limit_iqd", "limit_usd"):
            if attrs[field] is not None and attrs[field] <= 0:
                raise serializers.ValidationError({field: ["Enter a positive limit or null."]})
        return attrs


class BudgetDeleteSerializer(StrictSerializer):
    month = MonthField()
    version = serializers.IntegerField(min_value=0)


class BudgetListView(ProtectedAPIView):
    @transaction.atomic
    def get(self, request: Request) -> Response:
        values = validated_input(BudgetQuerySerializer, request.query_params)
        month = values["month"]
        lock_user(request.user)
        paginator = PageNumberPagination()
        active_categories = budgets.active_categories(request.user, month)
        if values.get("category_search"):
            active_categories = active_categories.filter(
                category_name_contains(values["category_search"])
            )
        if "category" in values:
            active_categories = active_categories.filter(pk=values["category"])
        categories = paginator.paginate_queryset(active_categories, request)
        return paginator.get_paginated_response(
            budgets.budget_rows(categories, request.user, month)
        )


class BudgetDetailView(ProtectedAPIView):
    @transaction.atomic
    def get(self, request: Request, pk: int) -> Response:
        values = validated_input(BudgetQuerySerializer, request.query_params)
        month = values["month"]
        lock_user(request.user)
        category = get_object_or_404(budgets.categories_for_month(request.user, month), pk=pk)
        return Response(budgets.budget_rows([category], request.user, month)[0])

    def post(self, request: Request, pk: int) -> Response:
        values = validated_input(BudgetInputSerializer, request.data)
        return Response(budgets.save_budget(request.user, pk, values))


class BudgetDeleteView(ProtectedAPIView):
    def post(self, request: Request, pk: int) -> Response:
        values = validated_input(BudgetDeleteSerializer, request.data)
        budgets.delete_budget(request.user, pk, **values)
        return Response(status=204)
