from django.shortcuts import get_object_or_404
from rest_framework.request import Request
from rest_framework.response import Response

from app.api_helpers import paginated, validated_input
from app.finance.api.debt_serializers import (
    DebtCreateSerializer,
    DebtFilterSerializer,
    DebtPersonFilterSerializer,
    DebtPersonSerializer,
    DebtSerializer,
    DebtUpdateSerializer,
    RepaymentCreateSerializer,
    RepaymentUpdateSerializer,
)
from app.finance.api.serializers import (
    NameInputSerializer,
    TransactionDeleteSerializer,
    TransactionSerializer,
)
from app.finance.services.debts import (
    add_person,
    closest_due_first,
    debts_for,
    delete_debt,
    delete_person,
    delete_repayment,
    grouped_by_person,
    people_for,
    rename_person,
    repayments_for,
    save_debt,
    save_repayment,
    undo_delete_debt,
    undo_delete_repayment,
)
from app.identity.api.views import ProtectedAPIView


class DebtPersonListView(ProtectedAPIView):
    def get(self, request: Request) -> Response:
        values = validated_input(DebtPersonFilterSerializer, request.query_params)
        queryset = people_for(request.user)
        if values.get("search"):
            queryset = queryset.filter(name__icontains=values["search"])
        return paginated(queryset, DebtPersonSerializer, request)

    def post(self, request: Request) -> Response:
        values = validated_input(NameInputSerializer, request.data)
        person = add_person(request.user, values["name"])
        return Response(DebtPersonSerializer(person).data, status=201)


class DebtPersonDetailView(ProtectedAPIView):
    def get(self, request: Request, pk: int) -> Response:
        return Response(
            DebtPersonSerializer(get_object_or_404(people_for(request.user), pk=pk)).data
        )

    def post(self, request: Request, pk: int) -> Response:
        values = validated_input(NameInputSerializer, request.data)
        return Response(DebtPersonSerializer(rename_person(request.user, pk, values["name"])).data)


class DebtPersonDeleteView(ProtectedAPIView):
    def post(self, request: Request, pk: int) -> Response:
        delete_person(request.user, pk)
        return Response(status=204)


class DebtListView(ProtectedAPIView):
    def get(self, request: Request) -> Response:
        values = validated_input(DebtFilterSerializer, request.query_params)
        queryset = debts_for(request.user)
        for field in ("person", "direction", "currency"):
            if field in values:
                queryset = queryset.filter(**{field: values[field]})
        if values.get("person_search"):
            queryset = queryset.filter(person__name__icontains=values["person_search"])
        if values["status"] == "open":
            queryset = queryset.filter(remaining__gt=0)
        elif values["status"] == "settled":
            queryset = queryset.filter(remaining=0)
        if "due_by" in values:
            queryset = queryset.filter(due_date__lte=values["due_by"])
        in_order = grouped_by_person if values["by_person"] else closest_due_first
        return paginated(in_order(queryset), DebtSerializer, request)

    def post(self, request: Request) -> Response:
        values = validated_input(DebtCreateSerializer, request.data)
        debt, created = save_debt(request.user, values)
        return Response(DebtSerializer(debt).data, status=201 if created else 200)


class DebtDetailView(ProtectedAPIView):
    def get(self, request: Request, pk: int) -> Response:
        return Response(DebtSerializer(get_object_or_404(debts_for(request.user), pk=pk)).data)

    def post(self, request: Request, pk: int) -> Response:
        values = validated_input(DebtUpdateSerializer, request.data)
        debt, _ = save_debt(request.user, values, pk)
        return Response(DebtSerializer(debt).data)


class DebtDeleteView(ProtectedAPIView):
    def post(self, request: Request, pk: int) -> Response:
        values = validated_input(TransactionDeleteSerializer, request.data)
        delete_debt(request.user, pk, values["version"])
        return Response(status=204)


class DebtUndoDeleteView(ProtectedAPIView):
    def post(self, request: Request, pk: int) -> Response:
        values = validated_input(TransactionDeleteSerializer, request.data)
        debt = undo_delete_debt(request.user, pk, values["version"])
        return Response(DebtSerializer(debt).data)


class RepaymentListView(ProtectedAPIView):
    def get(self, request: Request, pk: int) -> Response:
        validated_input(DebtPersonFilterSerializer, request.query_params)
        get_object_or_404(debts_for(request.user), pk=pk)
        return paginated(repayments_for(request.user, pk), TransactionSerializer, request)

    def post(self, request: Request, pk: int) -> Response:
        values = validated_input(RepaymentCreateSerializer, request.data)
        entry, created = save_repayment(request.user, pk, values)
        return Response(TransactionSerializer(entry).data, status=201 if created else 200)


class RepaymentDetailView(ProtectedAPIView):
    def get(self, request: Request, pk: int, entry_id: int) -> Response:
        get_object_or_404(debts_for(request.user), pk=pk)
        return Response(
            TransactionSerializer(
                get_object_or_404(repayments_for(request.user, pk), pk=entry_id)
            ).data
        )

    def post(self, request: Request, pk: int, entry_id: int) -> Response:
        values = validated_input(RepaymentUpdateSerializer, request.data)
        entry, _ = save_repayment(request.user, pk, values, entry_id)
        return Response(TransactionSerializer(entry).data)


class RepaymentDeleteView(ProtectedAPIView):
    def post(self, request: Request, pk: int, entry_id: int) -> Response:
        values = validated_input(TransactionDeleteSerializer, request.data)
        delete_repayment(request.user, pk, entry_id, values["version"])
        return Response(status=204)


class RepaymentUndoDeleteView(ProtectedAPIView):
    def post(self, request: Request, pk: int, entry_id: int) -> Response:
        values = validated_input(TransactionDeleteSerializer, request.data)
        entry = undo_delete_repayment(request.user, pk, entry_id, values["version"])
        return Response(TransactionSerializer(entry).data)
