from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.db import transaction
from django.db.models import Q, QuerySet, Sum
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.exceptions import APIException, ValidationError

from app.finance.models import (
    Account,
    Currency,
    ExpenseCategory,
    MoneyTransaction,
    TransactionKind,
)
from app.finance.services.exchanges import MAX_MONEY, exchange_amount, received_currency
from app.identity.models import User, UserSettings
from app.identity.services.locks import lock_user

MAX_BALANCE = MAX_MONEY
ARCHIVED_ACCOUNT_MESSAGE = "This account is archived. Restore it before changing its records."
BEFORE_OPENING_MESSAGE = (
    "This record is from before the account's opening date. Move the opening date back first."
)


class LedgerConflict(APIException):
    status_code = 409
    default_detail = "This transaction changed. Refresh Activity before trying again."


def transactions_for(user: User, filters: dict | None = None) -> QuerySet[MoneyTransaction]:
    queryset = MoneyTransaction.objects.filter(user=user, deleted_at__isnull=True).select_related(
        "account__opening", "destination__opening", "category", "debt__person"
    )
    values = filters or {}
    if "account" in values:
        queryset = queryset.filter(Q(account=values["account"]) | Q(destination=values["account"]))
    if values.get("account_search"):
        search = values["account_search"]
        queryset = queryset.filter(
            Q(account__name__icontains=search) | Q(destination__name__icontains=search)
        )
    if values.get("category_search"):
        search = values["category_search"]
        queryset = queryset.filter(
            Q(category__name_en__icontains=search) | Q(category__name_ar__icontains=search)
        )
    if values.get("note_search"):
        queryset = queryset.filter(note__icontains=values["note_search"])
    if "currency" in values:
        queryset = queryset.filter(Q(currency=values["currency"]) | Q(kind="exchange"))
    for field in ("category", "kind"):
        if field in values:
            queryset = queryset.filter(**{field: values[field]})
    if "start" in values:
        queryset = queryset.filter(date__gte=values["start"])
    if "end" in values:
        queryset = queryset.filter(date__lte=values["end"])
    return queryset


def day_totals(entries: QuerySet[MoneyTransaction], days: set[date]) -> list[dict]:
    """Income and spending of each whole day, newest first. Moved and debt money is neither."""
    totals: dict[date, dict] = {}
    rows = (
        entries.filter(date__in=days, kind__in=[TransactionKind.INCOME, TransactionKind.EXPENSE])
        .order_by()
        .values("date", "currency", "kind")
        .annotate(total=Sum("amount"))
    )
    for row in rows:
        day = totals.setdefault(
            row["date"],
            {currency: {"income": "0.00", "expense": "0.00"} for currency in Currency.values},
        )
        day[row["currency"]][row["kind"]] = f"{row['total']:.2f}"
    return [{"date": day.isoformat(), **totals[day]} for day in sorted(totals, reverse=True)]


def opening_date(recorded_at: datetime, zone: str) -> date:
    return timezone.localdate(recorded_at, ZoneInfo(zone))


def today_in(zone: str) -> date:
    return timezone.localdate(timezone.now(), ZoneInfo(zone))


def check_history(user: User, account_id: int, currency: str) -> None:
    account = Account.objects.select_related("opening").get(user=user, pk=account_id)
    balance = getattr(account.opening, currency.lower())
    days = (
        MoneyTransaction.objects.filter(
            Q(account=account) | Q(destination=account),
            user=user,
            deleted_at__isnull=True,
        )
        .filter(Q(currency=currency) | Q(kind=TransactionKind.EXCHANGE))
        .order_by()
        .values("date")
        .annotate(
            income=Sum(
                "amount",
                filter=Q(currency=currency)
                & (
                    Q(kind__in=[TransactionKind.INCOME, TransactionKind.DEBT_IN])
                    | Q(destination=account)
                ),
                default=Decimal("0"),
            ),
            expense=Sum(
                "amount",
                filter=Q(
                    account=account,
                    currency=currency,
                    kind__in=[
                        TransactionKind.EXPENSE,
                        TransactionKind.TRANSFER,
                        TransactionKind.EXCHANGE,
                        TransactionKind.DEBT_OUT,
                    ],
                ),
                default=Decimal("0"),
            ),
            exchanged=Sum(
                "received_amount",
                filter=Q(kind=TransactionKind.EXCHANGE) & ~Q(currency=currency),
                default=Decimal("0"),
            ),
        )
        .order_by("date")
    )
    # Date-only entries count incoming funds before outgoing funds on the same day.
    # Check every later closing balance, including incoming/outgoing transfers.
    for day in days.iterator(chunk_size=500):
        balance += day["income"] + day["exchanged"] - day["expense"]
        if balance < 0:
            raise ValidationError(
                {"amount": ["This change leaves insufficient funds on its date or a later date."]}
            )
        if balance > MAX_BALANCE:
            raise ValidationError(
                {"amount": ["This change exceeds the supported account balance."]}
            )


def creation_payload(values: dict) -> dict:
    payload = {
        field: str(values[field]) if field in {"date", "amount"} else values[field]
        for field in ("account", "category", "kind", "currency", "amount", "date", "note")
    }
    # Preserve pre-transfer request payloads so existing explicit retries still match.
    if values["kind"] == TransactionKind.TRANSFER:
        payload["destination"] = values["destination"]
    if values["kind"] == TransactionKind.EXCHANGE:
        payload["exchange_rate"] = str(values["exchange_rate"])
        payload["received_amount"] = str(values["received_amount"])
    return payload


def affected_accounts(entry: MoneyTransaction) -> set[tuple[int, str]]:
    affected = {(entry.account_id, entry.currency)}
    if entry.destination_id is not None:
        affected.add((entry.destination_id, entry.currency))
    if entry.kind == TransactionKind.EXCHANGE:
        affected.add((entry.account_id, received_currency(entry.currency)))
    return affected


def check_histories(user: User, affected: set[tuple[int, str]]) -> None:
    for account_id, currency in affected:
        check_history(user, account_id, currency)


def refuse_archived(*accounts: Account | None) -> None:
    """An archived account's money is settled: no edit, delete or undo may move it."""
    if any(account is not None and account.archived for account in accounts):
        raise ValidationError({"account": [ARCHIVED_ACCOUNT_MESSAGE]})


def tombstone(user: User, entry: MoneyTransaction) -> None:
    """Remove money but keep its row, so a retried create can never bring it back."""
    refuse_archived(entry.account, entry.destination)
    entry.deleted_at = timezone.now()
    entry.version += 1
    entry.save(update_fields=["deleted_at", "version", "updated_at"])
    check_histories(user, affected_accounts(entry))


def bring_back(user: User, entry: MoneyTransaction) -> None:
    """Undo a deletion under the same balance rules as recording the money again."""
    refuse_archived(entry.account, entry.destination)
    accounts = [account for account in (entry.account, entry.destination) if account is not None]
    # The opening date may have been corrected while this entry was deleted.
    if any(entry.date < account.opening.effective_date for account in accounts):
        raise ValidationError({"date": [BEFORE_OPENING_MESSAGE]})
    entry.deleted_at = None
    entry.version += 1
    entry.save(update_fields=["deleted_at", "version", "updated_at"])
    check_histories(user, affected_accounts(entry))


def editable_transaction(user: User, entry_id: int, version: int) -> MoneyTransaction:
    entry = get_object_or_404(transactions_for(user), pk=entry_id)
    if entry.debt_id is not None:
        raise ValidationError({"kind": ["Manage debt movements in Debts."]})
    if entry.version != version:
        raise LedgerConflict()
    refuse_archived(entry.account, entry.destination)
    return entry


def owned_account(user: User, account_id: int | None) -> Account | None:
    return Account.objects.filter(user=user, pk=account_id).select_related("opening").first()


def chosen_account(user: User, values: dict) -> Account:
    account = owned_account(user, values["account"])
    if account is None:
        raise ValidationError({"account": ["Choose one of your accounts."]})
    if account.archived:
        raise ValidationError({"account": ["Choose an active account."]})
    if values["date"] < account.opening.effective_date:
        raise ValidationError({"date": ["Choose a date on or after the account's opening date."]})
    return account


def chosen_destination(user: User, values: dict, account: Account) -> Account | None:
    if values["kind"] != TransactionKind.TRANSFER:
        return None
    destination = owned_account(user, values.get("destination"))
    if destination is None or destination.archived:
        raise ValidationError({"destination": ["Choose an active destination account."]})
    if destination.pk == account.pk:
        raise ValidationError({"destination": ["Choose a different account."]})
    if values["date"] < destination.opening.effective_date:
        raise ValidationError({"date": ["Choose a date on or after both accounts' opening dates."]})
    return destination


def chosen_category(user: User, values: dict, entry: MoneyTransaction) -> ExpenseCategory | None:
    if values["kind"] != TransactionKind.EXPENSE:
        return None
    category = ExpenseCategory.objects.filter(user=user, pk=values["category"]).first()
    # Categories hold no money, so a correction may keep the archived one it already uses.
    if category is None or (category.archived and entry.category_id != category.pk):
        raise ValidationError({"category": ["Choose an active expense category."]})
    return category


def exchange_terms(
    user: User, values: dict, entry: MoneyTransaction
) -> tuple[Decimal | None, Decimal | None]:
    """Return the rate and received amount, or neither for other kinds of transaction."""
    if values["kind"] != TransactionKind.EXCHANGE:
        return None, None
    # An existing exchange keeps its historical rate even after Settings is cleared.
    if (
        entry.kind != TransactionKind.EXCHANGE
        and not UserSettings.objects.filter(user=user, exchange_rate__isnull=False).exists()
    ):
        raise ValidationError({"exchange_rate": ["Save an exchange rate in Settings first."]})
    rate = values["exchange_rate"]
    received = exchange_amount(values["amount"], values["currency"], rate)
    if received != values["received_amount"]:
        raise ValidationError({"received_amount": ["Review the recalculated exchange amount."]})
    return rate, received


@transaction.atomic
def save_transaction(
    user: User, values: dict, entry_id: int | None = None
) -> tuple[MoneyTransaction, bool]:
    lock_user(user)
    if values["kind"] in {TransactionKind.DEBT_IN, TransactionKind.DEBT_OUT}:
        raise ValidationError({"kind": ["Manage debt movements in Debts."]})
    if entry_id is None:
        previous = MoneyTransaction.objects.filter(
            user=user, request_id=values["request_id"]
        ).first()
        if previous is not None:
            if previous.deleted_at is not None or previous.creation_payload != creation_payload(
                values
            ):
                raise LedgerConflict()
            return transactions_for(user).get(pk=previous.pk), False
        entry = MoneyTransaction(
            user=user, request_id=values["request_id"], creation_payload=creation_payload(values)
        )
        affected = set()
    else:
        entry = editable_transaction(user, entry_id, values["version"])
        affected = affected_accounts(entry)

    # Validate every choice before changing the entry, because the rules compare with it.
    account = chosen_account(user, values)
    if values["date"] > today_in(values["timezone"]):
        raise ValidationError({"date": ["Future transaction dates are not allowed."]})
    exchange_rate, received_amount = exchange_terms(user, values, entry)
    destination = chosen_destination(user, values, account)
    category = chosen_category(user, values, entry)

    entry.account = account
    entry.destination = destination
    entry.category = category
    entry.exchange_rate = exchange_rate
    entry.received_amount = received_amount
    for field in ("kind", "currency", "amount", "date", "note"):
        setattr(entry, field, values[field])
    if entry_id is not None:
        entry.version += 1
    entry.save()
    check_histories(user, affected | affected_accounts(entry))
    return transactions_for(user).get(pk=entry.pk), entry_id is None


@transaction.atomic
def delete_transaction(user: User, entry_id: int, version: int) -> None:
    lock_user(user)
    tombstone(user, editable_transaction(user, entry_id, version))


@transaction.atomic
def undo_delete_transaction(user: User, entry_id: int, version: int) -> MoneyTransaction:
    lock_user(user)
    # Debt money returns through Debts, which also checks what is still owed.
    entry = get_object_or_404(
        MoneyTransaction.objects.select_related("account__opening", "destination__opening"),
        user=user,
        pk=entry_id,
        debt__isnull=True,
        deleted_at__isnull=False,
    )
    if entry.version != version:
        raise LedgerConflict()
    bring_back(user, entry)
    return transactions_for(user).get(pk=entry.pk)
