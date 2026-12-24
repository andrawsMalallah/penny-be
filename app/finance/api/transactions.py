from datetime import date
from uuid import uuid4

from django.http import FileResponse
from django.shortcuts import get_object_or_404
from rest_framework.request import Request
from rest_framework.response import Response

from app.api_helpers import paginated, validated_input
from app.finance.api.serializers import (
    ActivityFilterSerializer,
    TransactionCreateSerializer,
    TransactionDeleteSerializer,
    TransactionExportSerializer,
    TransactionFilterSerializer,
    TransactionSerializer,
    TransactionUpdateSerializer,
)
from app.finance.services.ledger import (
    day_totals,
    delete_transaction,
    save_transaction,
    transactions_for,
    undo_delete_transaction,
)
from app.finance.services.transaction_export import export_transactions
from app.identity.api.views import ProtectedAPIView


class TransactionRequestIdView(ProtectedAPIView):
    def get(self, request: Request) -> Response:
        return Response({"request_id": str(uuid4())})


class TransactionListView(ProtectedAPIView):
    def get(self, request: Request) -> Response:
        values = validated_input(TransactionFilterSerializer, request.query_params)
        entries = transactions_for(request.user, values)
        response = paginated(entries, TransactionSerializer, request)
        # A day can continue on the next page, so its total cannot come from this page alone.
        days = {date.fromisoformat(row["date"]) for row in response.data["results"]}
        response.data["day_totals"] = day_totals(entries, days)
        return response

    def post(self, request: Request) -> Response:
        values = validated_input(TransactionCreateSerializer, request.data)
        entry, created = save_transaction(request.user, values)
        return Response(TransactionSerializer(entry).data, status=201 if created else 200)


class TransactionExportCountView(ProtectedAPIView):
    def get(self, request: Request) -> Response:
        values = validated_input(ActivityFilterSerializer, request.query_params)
        return Response({"count": transactions_for(request.user, values).count()})


class TransactionExportView(ProtectedAPIView):
    def get(self, request: Request) -> FileResponse:
        values = validated_input(TransactionExportSerializer, request.query_params)
        document = export_transactions(request.user, values)
        return FileResponse(
            document,
            as_attachment=True,
            filename=f"penny-activity-{values['language']}.csv",
            content_type="text/csv; charset=utf-8",
        )


class TransactionDetailView(ProtectedAPIView):
    def get(self, request: Request, pk: int) -> Response:
        return Response(
            TransactionSerializer(get_object_or_404(transactions_for(request.user), pk=pk)).data
        )

    def post(self, request: Request, pk: int) -> Response:
        values = validated_input(TransactionUpdateSerializer, request.data)
        entry, _ = save_transaction(request.user, values, pk)
        return Response(TransactionSerializer(entry).data)


class TransactionDeleteView(ProtectedAPIView):
    def post(self, request: Request, pk: int) -> Response:
        values = validated_input(TransactionDeleteSerializer, request.data)
        delete_transaction(request.user, pk, values["version"])
        return Response(status=204)


class TransactionUndoDeleteView(ProtectedAPIView):
    def post(self, request: Request, pk: int) -> Response:
        values = validated_input(TransactionDeleteSerializer, request.data)
        entry = undo_delete_transaction(request.user, pk, values["version"])
        return Response(TransactionSerializer(entry).data)
