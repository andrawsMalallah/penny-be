from collections.abc import Callable

from django.db.models import Q, QuerySet
from django.shortcuts import get_object_or_404
from rest_framework.exceptions import ValidationError
from rest_framework.request import Request
from rest_framework.response import Response

import app.finance.services.accounts as services
import app.finance.services.categories as categories
from app.api_helpers import paginated, validated_input
from app.finance.api.serializers import (
    AccountCreateSerializer,
    AccountInputSerializer,
    AccountSerializer,
    ArchivableFilterSerializer,
    ArchiveSerializer,
    CategoryArchiveSerializer,
    CategoryInputSerializer,
    CategorySerializer,
    GroupSerializer,
    NameInputSerializer,
    OptionalTimezoneSerializer,
    StrictSerializer,
)
from app.finance.models import AccountGroup
from app.identity.api.views import ProtectedAPIView


def name_contains(search: str) -> Q:
    return Q(name__icontains=search)


def archivable_page(
    queryset: QuerySet,
    serializer_class: type[AccountSerializer] | type[GroupSerializer] | type[CategorySerializer],
    request: Request,
    matches_search: Callable[[str], Q] = name_contains,
) -> Response:
    """Paginate records that can be archived, applying the shared archive and search filters."""
    # A plain dict keeps a blank archive filter invalid; query data would treat it as missing.
    values = validated_input(ArchivableFilterSerializer, request.query_params.dict())
    if values["archived"] != "all":
        queryset = queryset.filter(archived=values["archived"] == "true")
    if values.get("search"):
        queryset = queryset.filter(matches_search(values["search"]))
    return paginated(queryset, serializer_class, request)


class CategoryInitializeView(ProtectedAPIView):
    def post(self, request: Request) -> Response:
        validated_input(StrictSerializer, request.data)
        categories.initialize_categories(request.user)
        return Response(status=204)


class CategoryListView(ProtectedAPIView):
    def get(self, request: Request) -> Response:
        return archivable_page(
            categories.categories_for(request.user),
            CategorySerializer,
            request,
            categories.category_name_contains,
        )

    def post(self, request: Request) -> Response:
        values = validated_input(CategoryInputSerializer, request.data)
        return Response(
            CategorySerializer(categories.save_category(request.user, values)).data,
            status=201,
        )


class CategoryDetailView(ProtectedAPIView):
    def get(self, request: Request, pk: int) -> Response:
        return Response(
            CategorySerializer(
                get_object_or_404(categories.categories_for(request.user), pk=pk)
            ).data
        )

    def post(self, request: Request, pk: int) -> Response:
        values = validated_input(CategoryInputSerializer, request.data)
        return Response(CategorySerializer(categories.save_category(request.user, values, pk)).data)


class CategoryArchiveView(ProtectedAPIView):
    def get(self, request: Request, pk: int) -> Response:
        category = get_object_or_404(categories.categories_for(request.user), pk=pk)
        values = validated_input(OptionalTimezoneSerializer, request.query_params)
        return Response(categories.category_archive_blockers(request.user, category, **values))

    def post(self, request: Request, pk: int) -> Response:
        values = validated_input(CategoryArchiveSerializer, request.data)
        return Response(
            CategorySerializer(categories.archive_category(request.user, pk, **values)).data
        )


class GroupListView(ProtectedAPIView):
    def get(self, request: Request) -> Response:
        return archivable_page(
            AccountGroup.objects.filter(user=request.user), GroupSerializer, request
        )

    def post(self, request: Request) -> Response:
        values = validated_input(NameInputSerializer, request.data)
        return Response(
            GroupSerializer(services.save_group(request.user, values)).data,
            status=201,
        )


class GroupDetailView(ProtectedAPIView):
    def get(self, request: Request, pk: int) -> Response:
        return Response(
            GroupSerializer(get_object_or_404(AccountGroup, user=request.user, pk=pk)).data
        )

    def post(self, request: Request, pk: int) -> Response:
        values = validated_input(NameInputSerializer, request.data)
        return Response(GroupSerializer(services.save_group(request.user, values, pk)).data)


class GroupArchiveView(ProtectedAPIView):
    def post(self, request: Request, pk: int) -> Response:
        values = validated_input(ArchiveSerializer, request.data)
        return Response(
            GroupSerializer(services.archive_group(request.user, pk, values["archived"])).data
        )


class AccountListView(ProtectedAPIView):
    def get(self, request: Request) -> Response:
        accounts = services.accounts_for(request.user)
        group_id = request.query_params.get("group")
        if group_id is not None:
            if group_id == "none":
                accounts = accounts.filter(group__isnull=True)
            elif not group_id.isdecimal() or int(group_id) < 1:
                raise ValidationError({"group": ["Choose a valid group."]})
            else:
                group = get_object_or_404(AccountGroup, user=request.user, pk=int(group_id))
                accounts = accounts.filter(group=group)
        return archivable_page(accounts, AccountSerializer, request)

    def post(self, request: Request) -> Response:
        values = validated_input(AccountCreateSerializer, request.data)
        return Response(
            AccountSerializer(services.save_account(request.user, values)).data,
            status=201,
        )


class AccountDetailView(ProtectedAPIView):
    def get(self, request: Request, pk: int) -> Response:
        return Response(
            AccountSerializer(get_object_or_404(services.accounts_for(request.user), pk=pk)).data
        )

    def post(self, request: Request, pk: int) -> Response:
        values = validated_input(AccountInputSerializer, request.data)
        return Response(AccountSerializer(services.save_account(request.user, values, pk)).data)


class AccountArchiveView(ProtectedAPIView):
    def get(self, request: Request, pk: int) -> Response:
        account = get_object_or_404(services.accounts_for(request.user), pk=pk)
        return Response(services.account_archive_blockers(request.user, account))

    def post(self, request: Request, pk: int) -> Response:
        values = validated_input(ArchiveSerializer, request.data)
        return Response(
            AccountSerializer(services.archive_account(request.user, pk, values["archived"])).data
        )
