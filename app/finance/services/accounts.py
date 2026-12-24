from datetime import date
from decimal import Decimal

from django.db import transaction
from django.db.models import (
    Case,
    DecimalField,
    F,
    OuterRef,
    Q,
    QuerySet,
    Subquery,
    Sum,
    Value,
    When,
)
from django.db.models.functions import Coalesce
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.exceptions import APIException, ValidationError

from app.finance.models import (
    Account,
    AccountGroup,
    MoneyTransaction,
    OpeningBalance,
)
from app.finance.services.debts import debts_for
from app.finance.services.ledger import check_histories, opening_date, today_in
from app.finance.services.recurring import NAMED_BLOCKERS, unfinished_plans, waiting_plans
from app.identity.models import User, UserSettings
from app.identity.services.locks import lock_user


class AccountConflict(APIException):
    status_code = 409
    default_detail = "This account changed. Cancel and refresh Accounts before editing again."


def accounts_for(user: User) -> QuerySet[Account]:
    money_field = DecimalField(max_digits=30, decimal_places=2)
    annotations = {}
    for currency in ("IQD", "USD"):
        movements = (
            MoneyTransaction.objects.filter(
                Q(account=OuterRef("pk")) | Q(destination=OuterRef("pk")),
                user=user,
                deleted_at__isnull=True,
            )
            .filter(Q(currency=currency) | Q(kind="exchange"))
            .order_by()
            # Group the correlated aggregate once for this user, across both sides.
            # Grouping by source account would split incoming transfers into rows.
            .annotate(owner_id=Value(user.pk))
            .values("owner_id")
            .annotate(
                total=Sum(
                    Case(
                        When(Q(kind="exchange") & ~Q(currency=currency), then=F("received_amount")),
                        When(kind__in=["income", "debt_in"], then=F("amount")),
                        When(destination=OuterRef("pk"), then=F("amount")),
                        default=-F("amount"),
                        output_field=money_field,
                    )
                )
            )
            .values("total")
        )
        annotations[f"balance_{currency.lower()}"] = F(f"opening__{currency.lower()}") + Coalesce(
            Subquery(movements, output_field=money_field),
            Value(Decimal("0")),
            output_field=money_field,
        )
    return (
        Account.objects.filter(user=user).select_related("group", "opening").annotate(**annotations)
    )


def available_group(user: User, group_id: int | None) -> AccountGroup | None:
    if group_id is None:
        return None
    group = AccountGroup.objects.filter(user=user, pk=group_id, archived=False).first()
    if group is None:
        raise ValidationError({"group": ["Choose an active group from your accounts."]})
    return group


def unique_name(
    model: type[Account] | type[AccountGroup], user: User, name: str, pk: int | None
) -> None:
    if model.objects.filter(user=user, name__iexact=name).exclude(pk=pk).exists():
        raise ValidationError({"name": ["This name is already used, including archived items."]})


@transaction.atomic
def save_group(user: User, values: dict, group_id: int | None = None) -> AccountGroup:
    lock_user(user)
    group = (
        get_object_or_404(AccountGroup, user=user, pk=group_id)
        if group_id
        else AccountGroup(user=user)
    )
    if group.archived:
        raise ValidationError({"name": ["Restore this group before editing it."]})
    unique_name(AccountGroup, user, values["name"], group_id)
    group.name = values["name"]
    group.save()
    return group


def check_opening_date(user: User, account: Account, opened_on: date, zone: str) -> None:
    if opened_on > today_in(zone):
        raise ValidationError({"opening_date": ["Future dates are not allowed."]})
    if (
        account.pk
        and MoneyTransaction.objects.filter(
            Q(account=account) | Q(destination=account),
            user=user,
            deleted_at__isnull=True,
            date__lt=opened_on,
        ).exists()
    ):
        raise ValidationError(
            {"opening_date": ["The opening date cannot be after this account's first entry."]}
        )
    # A payment due before the opening date could no longer be confirmed on its own date.
    if account.pk and any(
        plan.waiting_since < opened_on
        for plan in waiting_plans(user, today_in(zone))
        if plan.account_id == account.pk
    ):
        raise ValidationError(
            {
                "opening_date": [
                    "A recurring payment from before this date is still waiting. "
                    "Confirm or skip it first, or choose an earlier date."
                ]
            }
        )


def save_opening(user: User, account: Account, values: dict) -> None:
    """Record opening money, or correct it without turning the difference into income."""
    zone = values.get("timezone", user.timezone)
    opening = OpeningBalance.objects.filter(account=account).first()
    if opening is None:
        opening = OpeningBalance(account=account, effective_date=opening_date(timezone.now(), zone))
    if "opening_date" in values:
        check_opening_date(user, account, values["opening_date"], zone)
        opening.effective_date = values["opening_date"]
    opening.iqd = values.get("opening_iqd", opening.iqd)
    opening.usd = values.get("opening_usd", opening.usd)
    opening.save()
    check_histories(user, {(account.pk, "IQD"), (account.pk, "USD")})


@transaction.atomic
def save_account(user: User, values: dict, account_id: int | None = None) -> Account:
    # Finance/settings writes share the user lock so archive/default changes cannot race.
    lock_user(user)
    account = (
        get_object_or_404(Account, user=user, pk=account_id) if account_id else Account(user=user)
    )
    if account.archived:
        raise ValidationError({"name": ["Restore this account before editing it."]})
    target_fields = {"target_iqd", "target_usd"} & values.keys()
    opening_fields = {"opening_iqd", "opening_usd", "opening_date"} & values.keys()
    # Older metadata-only requests preserve money fields. Changing those needs the read version.
    if account_id and (target_fields or opening_fields):
        if "target_version" not in values:
            raise ValidationError({"target_version": ["Refresh the account before editing it."]})
        if values["target_version"] != account.target_version:
            raise AccountConflict()
        account.target_version += 1
    for field in target_fields:
        setattr(account, field, values[field])
    unique_name(Account, user, values["name"], account_id)
    account.name = values["name"]
    account.group = available_group(user, values["group"])
    account.save()
    if account_id is None or opening_fields:
        save_opening(user, account, values)
    return accounts_for(user).get(pk=account.pk)


def account_archive_blockers(user: User, account: Account) -> dict:
    """List what still depends on an account from accounts_for, so the page can say exactly."""
    people = (
        debts_for(user)
        .filter(account=account, remaining__gt=0)
        .order_by("person__name")
        .values_list("person__name", flat=True)
    )
    return {
        "balance_iqd": f"{account.balance_iqd:.2f}",
        "balance_usd": f"{account.balance_usd:.2f}",
        **unfinished_plans(user, account=account),
        "debt_count": people.count(),
        "debts": list(people[:NAMED_BLOCKERS]),
    }


def refuse_linked_account(user: User, account: Account) -> None:
    blockers = account_archive_blockers(user, account)
    errors = {}
    if account.balance_iqd or account.balance_usd:
        errors["balance"] = ["This account still holds money. Move it to another account first."]
    if blockers["plan_count"]:
        errors["plans"] = ["Stop this account's recurring plans or move them to another account."]
    if blockers["debt_count"]:
        errors["debts"] = ["Settle this account's open debts or move them to another account."]
    if errors:
        raise ValidationError(errors)


@transaction.atomic
def archive_account(user: User, account_id: int, archived: bool) -> Account:
    lock_user(user)
    account = get_object_or_404(accounts_for(user), pk=account_id)
    if archived and not account.archived:
        refuse_linked_account(user, account)
    if not archived and account.group is not None and account.group.archived:
        # An active account never sits in an archived group, so both come back together.
        account.group.archived = False
        account.group.save(update_fields=["archived"])
    account.archived = archived
    account.save(update_fields=["archived"])
    if archived:
        UserSettings.objects.filter(user=user, default_account=account).update(default_account=None)
    return account


@transaction.atomic
def archive_group(user: User, group_id: int, archived: bool) -> AccountGroup:
    lock_user(user)
    group = get_object_or_404(AccountGroup, pk=group_id, user=user)
    if archived and Account.objects.filter(group=group, archived=False).exists():
        raise ValidationError({"group": ["Move or archive this group's active accounts first."]})
    group.archived = archived
    group.save(update_fields=["archived"])
    return group
