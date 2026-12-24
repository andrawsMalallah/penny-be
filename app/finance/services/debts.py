from datetime import date
from decimal import Decimal
from uuid import uuid4

from django.db import transaction
from django.db.models import (
    Case,
    Count,
    DecimalField,
    Exists,
    F,
    Min,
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
    Debt,
    DebtDirection,
    DebtOrigin,
    DebtPerson,
    MoneyTransaction,
    TransactionKind,
)
from app.finance.services.ledger import (
    affected_accounts,
    bring_back,
    check_histories,
    owned_account,
    refuse_archived,
    today_in,
    tombstone,
)
from app.identity.models import User
from app.identity.services.locks import lock_user

REPAYMENTS = Q(movements__debt_role="repayment", movements__deleted_at__isnull=True)


class DebtConflict(APIException):
    status_code = 409
    default_detail = "This debt changed. Refresh Debts before trying again."


def debts_for(user: User) -> QuerySet[Debt]:
    money = DecimalField(max_digits=30, decimal_places=2)
    return (
        Debt.objects.filter(user=user, deleted_at__isnull=True)
        .select_related("person", "account__opening")
        .annotate(
            repaid=Coalesce(
                Sum("movements__amount", filter=REPAYMENTS), Value(Decimal("0")), output_field=money
            ),
            repayment_count=Count("movements", filter=REPAYMENTS),
            first_repayment=Min("movements__date", filter=REPAYMENTS),
        )
        .annotate(remaining=F("amount") - F("repaid"))
        .order_by("person__name", "-date", "-id")
    )


CLOSEST_DUE = (
    Case(When(remaining__gt=0, then=0), default=1),
    F("due_date").asc(nulls_last=True),
    "person__name",
    "-date",
    "-id",
)


def closest_due_first(debts: QuerySet[Debt]) -> QuerySet[Debt]:
    """Debts still open by their due date, then those without one, then settled debts."""
    return debts.order_by(*CLOSEST_DUE)


def grouped_by_person(debts: QuerySet[Debt]) -> QuerySet[Debt]:
    """Each person's debts together, starting with whoever has the closest open due date."""
    open_debts = debts.filter(person=OuterRef("person"), remaining__gt=0)
    due_dates = open_debts.order_by(F("due_date").asc(nulls_last=True)).values("due_date")
    return debts.annotate(
        person_has_open=Exists(open_debts), person_closest_due=Subquery(due_dates[:1])
    ).order_by(
        "-person_has_open",
        F("person_closest_due").asc(nulls_last=True),
        "person__name",
        "person_id",
        *CLOSEST_DUE,
    )


def repayments_for(user: User, debt_id: int) -> QuerySet[MoneyTransaction]:
    return MoneyTransaction.objects.filter(
        user=user, debt_id=debt_id, debt_role="repayment", deleted_at__isnull=True
    ).select_related("account__opening", "category", "destination__opening", "debt__person")


def payload(values: dict, fields: tuple[str, ...]) -> dict:
    return {
        field: str(values[field]) if isinstance(values[field], (date, Decimal)) else values[field]
        for field in fields
    }


DEBT_FIELDS = (
    "person",
    "person_name",
    "direction",
    "origin",
    "account",
    "currency",
    "amount",
    "date",
    "due_date",
    "note",
)
PAYMENT_FIELDS = ("account", "amount", "date", "note")


def validate_date(value: date, zone: str) -> None:
    if value > today_in(zone):
        raise ValidationError({"date": ["Future dates are not allowed."]})


def check_version(entry: Debt | MoneyTransaction, version: int) -> None:
    if entry.version != version:
        raise DebtConflict()


def check_debt_correction(debt: Debt, values: dict) -> None:
    """Keep a corrected debt consistent with the repayments already recorded against it."""
    if values["amount"] < debt.repaid:
        raise ValidationError(
            {"amount": ["Remove or correct repayments before reducing the debt below their total."]}
        )
    if debt.repayment_count and (
        values["currency"] != debt.currency or values["direction"] != debt.direction
    ):
        raise ValidationError(
            {"currency": ["Remove repayments before changing the debt currency or direction."]}
        )
    if debt.first_repayment and values["date"] > debt.first_repayment:
        raise ValidationError({"date": ["The debt date cannot follow its repayments."]})


def check_repayment_fits(debt: Debt, amount: Decimal, paid_on: date, available: Decimal) -> None:
    if amount > available:
        raise ValidationError({"amount": ["Repayment cannot exceed the remaining debt."]})
    if paid_on < debt.date:
        raise ValidationError({"date": ["Repayment cannot predate the debt."]})


def chosen_person(user: User, values: dict) -> DebtPerson:
    if values["person"] is not None:
        return get_object_or_404(DebtPerson, user=user, pk=values["person"])
    existing = person_named(user, values["person_name"])
    return existing or DebtPerson.objects.create(user=user, name=values["person_name"])


def person_named(user: User, name: str) -> DebtPerson | None:
    """The person with this name, even when deleted."""
    return DebtPerson.objects.filter(user=user, name__iexact=name).first()


def people_for(user: User) -> QuerySet[DebtPerson]:
    """Everyone the user has not deleted, with or without debts."""
    unsettled = debts_for(user).filter(person=OuterRef("pk"), remaining__gt=0)
    return (
        DebtPerson.objects.filter(user=user, deleted_at__isnull=True)
        .annotate(
            debt_count=Count("debt", filter=Q(debt__deleted_at__isnull=True)),
            has_unsettled_debt=Exists(unsettled),
        )
        # Counting drops the model's own order.
        .order_by("name", "id")
    )


def with_listed_person(user: User, debt_id: int) -> Debt:
    """The saved debt, bringing its deleted person back while money is still owed."""
    debt = debts_for(user).get(pk=debt_id)
    if debt.remaining > 0 and debt.person.deleted_at is not None:
        debt.person.deleted_at = None
        debt.person.save(update_fields=["deleted_at"])
    return debt


@transaction.atomic
def add_person(user: User, name: str) -> DebtPerson:
    lock_user(user)
    person = person_named(user, name)
    if person is None:
        person = DebtPerson(user=user)
    elif person.deleted_at is None:
        raise ValidationError({"name": ["Another person already has this name."]})
    person.name = name
    person.deleted_at = None
    person.save()
    return people_for(user).get(pk=person.pk)


@transaction.atomic
def delete_person(user: User, person_id: int) -> None:
    lock_user(user)
    person = get_object_or_404(people_for(user), pk=person_id)
    if person.has_unsettled_debt:
        raise ValidationError(
            {"person": ["This person has unsettled debts. Settle or delete them first."]}
        )
    if Debt.objects.filter(user=user, person=person).exists():
        # Settled debts still show the name, and a deleted debt may be undone.
        person.deleted_at = timezone.now()
        person.save(update_fields=["deleted_at"])
    else:
        person.delete()


@transaction.atomic
def rename_person(user: User, person_id: int, name: str) -> DebtPerson:
    lock_user(user)
    person = get_object_or_404(people_for(user), pk=person_id)
    namesake = person_named(user, name)
    if namesake is not None and namesake.pk != person.pk:
        if namesake.deleted_at is None:
            raise ValidationError({"name": ["Another person already has this name."]})
        # A deleted person with the same name is the same person, so their debts join.
        Debt.objects.filter(user=user, person=namesake).update(person=person)
        namesake.delete()
    person.name = name
    person.save(update_fields=["name"])
    return people_for(user).get(pk=person.pk)


def movement_kind(debt: Debt, role: str) -> TransactionKind:
    incoming = (
        debt.direction == DebtDirection.I_OWE
        if role == "principal"
        else debt.direction == DebtDirection.OWED_TO_ME
    )
    return TransactionKind.DEBT_IN if incoming else TransactionKind.DEBT_OUT


def sync_movement(
    user: User, debt: Debt, values: dict, role: str, entry: MoneyTransaction | None = None
) -> MoneyTransaction:
    affected = affected_accounts(entry) if entry is not None else set()
    if entry is not None and entry.deleted_at is None:
        refuse_archived(entry.account)
    account = owned_account(user, values["account"])
    if account is None or account.archived:
        raise ValidationError({"account": ["Choose an active account that belongs to you."]})
    if values["date"] < account.opening.effective_date:
        raise ValidationError({"date": ["Choose a date on or after the account opening date."]})
    if entry is None:
        entry = MoneyTransaction(
            user=user,
            # Debt and money-create UUID namespaces are independent. Only repayments
            # expose a money draft UUID; the debt request guards principal retries.
            request_id=uuid4() if role == "principal" else values["request_id"],
            creation_payload=values.get("creation_payload", {}),
        )
    entry.account = account
    entry.debt = debt
    entry.debt_role = role
    entry.kind = movement_kind(debt, role)
    entry.currency = debt.currency
    entry.amount = values["amount"]
    entry.date = values["date"]
    entry.note = values["note"]
    entry.deleted_at = None
    if entry.pk:
        entry.version += 1
    entry.save()
    check_histories(user, affected | affected_accounts(entry))
    return entry


@transaction.atomic
def save_debt(user: User, values: dict, debt_id: int | None = None) -> tuple[Debt, bool]:
    lock_user(user)
    if debt_id is None:
        previous = Debt.objects.filter(user=user, request_id=values["request_id"]).first()
        if previous is not None:
            if previous.deleted_at is not None or previous.creation_payload != payload(
                values, DEBT_FIELDS
            ):
                raise DebtConflict()
            return debts_for(user).get(pk=previous.pk), False
        debt = Debt(
            user=user,
            request_id=values["request_id"],
            creation_payload=payload(values, DEBT_FIELDS),
        )
    else:
        debt = get_object_or_404(debts_for(user), pk=debt_id)
        check_version(debt, values["version"])
        check_debt_correction(debt, values)
    validate_date(values["date"], values["timezone"])
    # A new debt has no recorded movement yet.
    principal = debt.movements.filter(debt_role="principal").first() if debt.pk else None
    if principal is not None and principal.deleted_at is None:
        refuse_archived(principal.account)
    debt.person = chosen_person(user, values)
    for field in ("direction", "origin", "currency", "amount", "date", "due_date", "note"):
        setattr(debt, field, values[field])
    # Validate ownership before assigning a foreign account, even when the DB FK exists.
    debt.account = owned_account(user, values["account"])
    if values["account"] is not None and debt.account is None:
        raise ValidationError({"account": ["Choose one of your accounts."]})
    if debt_id is not None:
        debt.version += 1
    debt.save()
    if debt.origin == DebtOrigin.MOVEMENT:
        sync_movement(user, debt, values, "principal", principal)
    elif principal is not None and principal.deleted_at is None:
        tombstone(user, principal)
    return with_listed_person(user, debt.pk), debt_id is None


@transaction.atomic
def delete_debt(user: User, debt_id: int, version: int) -> None:
    lock_user(user)
    debt = get_object_or_404(debts_for(user), pk=debt_id)
    check_version(debt, version)
    if debt.repayment_count:
        raise ValidationError({"amount": ["Delete the repayments before deleting this debt."]})
    principal = MoneyTransaction.objects.filter(
        user=user, debt=debt, debt_role="principal", deleted_at__isnull=True
    ).first()
    if principal is not None:
        tombstone(user, principal)
    debt.deleted_at = timezone.now()
    debt.version += 1
    debt.save(update_fields=["deleted_at", "version", "updated_at"])


@transaction.atomic
def undo_delete_debt(user: User, debt_id: int, version: int) -> Debt:
    lock_user(user)
    debt = get_object_or_404(Debt, user=user, pk=debt_id, deleted_at__isnull=False)
    check_version(debt, version)
    # A debt corrected to "existing" keeps an old deleted movement that must stay deleted.
    if debt.origin == DebtOrigin.MOVEMENT:
        bring_back(user, debt.movements.get(debt_role="principal"))
    debt.deleted_at = None
    debt.version += 1
    debt.save(update_fields=["deleted_at", "version", "updated_at"])
    return with_listed_person(user, debt.pk)


@transaction.atomic
def save_repayment(
    user: User, debt_id: int, values: dict, entry_id: int | None = None
) -> tuple[MoneyTransaction, bool]:
    lock_user(user)
    debt = get_object_or_404(debts_for(user), pk=debt_id)
    if entry_id is None:
        previous = MoneyTransaction.objects.filter(
            user=user, request_id=values["request_id"]
        ).first()
        original = {"debt": debt_id, **payload(values, PAYMENT_FIELDS)}
        if previous is not None:
            if (
                previous.deleted_at is not None
                or previous.debt_id != debt_id
                or previous.debt_role != "repayment"
                or previous.creation_payload != original
            ):
                raise DebtConflict()
            return repayments_for(user, debt_id).get(pk=previous.pk), False
        values = {**values, "creation_payload": original}
        entry = None
        available = debt.remaining
    else:
        entry = get_object_or_404(repayments_for(user, debt_id), pk=entry_id)
        check_version(entry, values["version"])
        refuse_archived(debt.account)
        available = debt.remaining + entry.amount
    validate_date(values["date"], values["timezone"])
    check_repayment_fits(debt, values["amount"], values["date"], available)
    entry = sync_movement(user, debt, values, "repayment", entry)
    debt.version += 1
    debt.save(update_fields=["version", "updated_at"])
    with_listed_person(user, debt.pk)
    return repayments_for(user, debt_id).get(pk=entry.pk), entry_id is None


@transaction.atomic
def delete_repayment(user: User, debt_id: int, entry_id: int, version: int) -> None:
    lock_user(user)
    debt = get_object_or_404(debts_for(user), pk=debt_id)
    entry = get_object_or_404(repayments_for(user, debt_id), pk=entry_id)
    check_version(entry, version)
    # Its archived account needed this debt settled, whichever account the money went to.
    refuse_archived(debt.account)
    tombstone(user, entry)
    debt.version += 1
    debt.save(update_fields=["version", "updated_at"])
    with_listed_person(user, debt.pk)


@transaction.atomic
def undo_delete_repayment(
    user: User, debt_id: int, entry_id: int, version: int
) -> MoneyTransaction:
    lock_user(user)
    debt = get_object_or_404(debts_for(user), pk=debt_id)
    entry = get_object_or_404(
        MoneyTransaction,
        user=user,
        debt=debt,
        debt_role="repayment",
        pk=entry_id,
        deleted_at__isnull=False,
    )
    check_version(entry, version)
    # The debt may have been corrected since; its old repayment must still belong to it.
    if entry.currency != debt.currency or entry.kind != movement_kind(debt, "repayment"):
        raise DebtConflict()
    check_repayment_fits(debt, entry.amount, entry.date, debt.remaining)
    bring_back(user, entry)
    debt.version += 1
    debt.save(update_fields=["version", "updated_at"])
    return repayments_for(user, debt_id).get(pk=entry.pk)
