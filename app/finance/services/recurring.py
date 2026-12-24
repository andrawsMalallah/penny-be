"""Virtual due slots and durable outcomes: no scheduler and no GET initialization."""

from calendar import monthrange
from collections import defaultdict
from collections.abc import Iterable, Iterator
from datetime import date, timedelta
from itertools import islice
from uuid import uuid4

from django.db import transaction
from django.db.models import Q, QuerySet
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.exceptions import APIException, ValidationError

from app.finance.models import (
    Account,
    ExpenseCategory,
    RecurringFrequency,
    RecurringOutcome,
    RecurringSchedule,
    RecurringState,
    RecurringWindow,
)
from app.finance.services.ledger import save_transaction, today_in
from app.identity.models import User
from app.identity.services.locks import lock_user

# Enough names to recognize what blocks archiving, without an unbounded list.
NAMED_BLOCKERS = 5
# Counting stops here, so an ancient weekly plan cannot make the list slow.
MOST_WAITING_COUNTED = 100
TIMING_FIELDS = ("frequency", "start_date", "end_date")
# Saved as the original request, so an explicit retry can be recognized.
PLAN_FIELDS = ("name", "kind", "account", "category", "currency", "amount", "note", *TIMING_FIELDS)


class RecurringConflict(APIException):
    status_code = 409
    default_detail = "This schedule or occurrence changed. Refresh before trying again."


def schedules_for(user: User) -> QuerySet[RecurringSchedule]:
    return RecurringSchedule.objects.filter(user=user, deleted_at__isnull=True).select_related(
        "account__opening", "category"
    )


def unfinished_plans(user: User, **used_record: Account | ExpenseCategory) -> dict:
    """Name the running or paused plans that still need an account or category."""
    names = (
        schedules_for(user)
        .filter(**used_record)
        .exclude(state=RecurringState.STOPPED)
        .values_list("name", flat=True)
    )
    return {"plan_count": names.count(), "plans": list(names[:NAMED_BLOCKERS])}


@transaction.atomic
def delete_stopped_schedule(user: User, pk: int, version: int) -> None:
    lock_user(user)
    schedule = get_object_or_404(schedules_for(user), pk=pk)
    check_version(schedule, version)
    if schedule.state != RecurringState.STOPPED:
        raise ValidationError({"state": ["Stop this plan before deleting it."]})
    # Retain windows and outcomes so posted entries and resolved dates remain auditable.
    schedule.deleted_at = timezone.now()
    schedule.version += 1
    schedule.save(update_fields=["deleted_at", "version"])


def dates_from(anchor: date, frequency: str, begins: date, ends: date) -> Iterator[date]:
    """Jump to the requested interval without iterating earlier years or drifting dates."""
    if frequency == RecurringFrequency.WEEKLY:
        ordinal = max(0, (begins - anchor).days + 6) // 7
        while True:
            try:
                candidate = anchor + timedelta(weeks=ordinal)
            except OverflowError:
                return
            if candidate > ends:
                return
            yield candidate
            ordinal += 1
    else:
        step = 12 if frequency == RecurringFrequency.YEARLY else 1
        elapsed = (begins.year - anchor.year) * 12 + begins.month - anchor.month
        ordinal = max(0, elapsed // step)
        while True:
            absolute = anchor.year * 12 + anchor.month - 1 + ordinal * step
            year, month_index = divmod(absolute, 12)
            if year > 9999:
                return
            candidate = date(
                year, month_index + 1, min(anchor.day, monthrange(year, month_index + 1)[1])
            )
            if candidate > ends:
                return
            if candidate >= begins:
                yield candidate
            ordinal += 1


def answered_dates() -> QuerySet[RecurringOutcome]:
    """Due dates already confirmed or skipped."""
    # Deleting the recorded entry makes its date due again; skipped dates have none.
    return RecurringOutcome.objects.filter(transaction__deleted_at__isnull=True)


def mark_waiting(plans: Iterable[RecurringSchedule], today: date) -> list[RecurringSchedule]:
    """Give each plan its waiting_count and waiting_since: due dates nobody answered yet."""
    marked = list(plans)
    # Pausing keeps earlier dates waiting. A stopped plan never asks for an answer.
    answerable = [plan.pk for plan in marked if plan.state != RecurringState.STOPPED]
    answered = defaultdict(set)
    for plan_id, day in (
        answered_dates()
        .filter(schedule__in=answerable)
        .values_list("schedule_id", "scheduled_date")
    ):
        answered[plan_id].add(day)
    waiting = defaultdict(list)
    # Windows come oldest first, so each plan's dates are collected oldest first too.
    for window in RecurringWindow.objects.filter(schedule__in=answerable, begins__lte=today):
        plan_id = window.schedule_id
        due_dates = dates_from(
            window.anchor, window.frequency, window.begins, min(today, window.ends or today)
        )
        unanswered = (day for day in due_dates if day not in answered[plan_id])
        waiting[plan_id] += islice(unanswered, MOST_WAITING_COUNTED - len(waiting[plan_id]))
    for plan in marked:
        plan.waiting_count = len(waiting[plan.pk])
        plan.waiting_since = waiting[plan.pk][0] if waiting[plan.pk] else None
    return marked


def waiting_plans(user: User, today: date) -> list[RecurringSchedule]:
    """Plans with a date nobody confirmed or skipped yet, longest waiting first."""
    unfinished = schedules_for(user).exclude(state=RecurringState.STOPPED)
    return sorted(
        (plan for plan in mark_waiting(unfinished, today) if plan.waiting_count),
        key=lambda plan: (plan.waiting_since, plan.name, plan.pk),
    )


def most_waiting_first(plans: QuerySet[RecurringSchedule], today: date) -> list[RecurringSchedule]:
    """Plans that need the most answers first; equal ones keep their usual order."""
    return sorted(mark_waiting(plans, today), key=lambda plan: -plan.waiting_count)


def pending(schedule: RecurringSchedule, today: date, after: date | None = None) -> dict:
    if after == date.max:
        return {"results": [], "next_cursor": None}
    lower = after + timedelta(days=1) if after else date.min
    windows = schedule.windows.filter(begins__lte=today).filter(
        Q(ends__isnull=True) | Q(ends__gte=lower)
    )
    # Bound both timing-history and date scans, including ancient backlogs.
    sampled_windows = list(windows[:101])

    def candidates() -> Iterator[date]:
        for window in sampled_windows[:100]:
            yield from dates_from(
                window.anchor,
                window.frequency,
                max(lower, window.begins),
                min(today, window.ends or today),
            )

    sampled = list(islice(candidates(), 101))
    settled = set(
        answered_dates()
        .filter(schedule=schedule, scheduled_date__in=sampled[:100])
        .values_list("scheduled_date", flat=True)
    )
    available = [day for day in sampled[:100] if day not in settled]
    result = available[:10]
    more = len(available) > 10 or len(sampled) > 100 or len(sampled_windows) > 100
    cursor = result[-1] if len(available) > 10 else (sampled[99] if len(sampled) > 100 else None)
    if more and cursor is None:
        # Empty historical timing windows still advance the bounded scan.
        cursor = min(today, sampled_windows[99].ends or today)
        if cursor <= (after or date.min):
            more = False
    return {
        "results": [day.isoformat() for day in result],
        "next_cursor": cursor.isoformat() if more and cursor else None,
    }


def check_version(schedule: RecurringSchedule, version: int) -> None:
    if schedule.version != version:
        raise RecurringConflict()


def close_future(schedule: RecurringSchedule, today: date) -> None:
    schedule.windows.filter(begins__gt=today).delete()
    schedule.windows.filter(Q(ends__isnull=True) | Q(ends__gt=today)).update(ends=today)


def open_window(schedule: RecurringSchedule, begins: date) -> None:
    if schedule.end_date is None or begins <= schedule.end_date:
        schedule.windows.create(
            frequency=schedule.frequency,
            anchor=schedule.start_date,
            begins=begins,
            ends=schedule.end_date,
        )


def creation_payload(values: dict) -> dict:
    text_fields = {"amount", "start_date", "end_date"}
    return {
        field: str(values[field]) if field in text_fields else values[field]
        for field in PLAN_FIELDS
    }


def chosen_account(user: User, values: dict) -> Account:
    account = get_object_or_404(
        Account.objects.filter(user=user).select_related("opening"), pk=values["account"]
    )
    if account.archived:
        raise ValidationError({"account": ["Choose an active account."]})
    return account


def chosen_category(user: User, values: dict) -> ExpenseCategory | None:
    if values["category"] is None:
        return None
    category = get_object_or_404(ExpenseCategory, user=user, pk=values["category"])
    if category.archived:
        raise ValidationError({"category": ["Choose an active category."]})
    return category


def timing_today(schedule: RecurringSchedule, zone: str) -> date:
    """A timezone change near midnight must not rewind a previous timing decision."""
    return max(today_in(zone), schedule.timing_boundary or date.min)


def resume_after(schedule: RecurringSchedule, today: date) -> None:
    """Changed or resumed timing applies from tomorrow, leaving earlier due dates alone."""
    if today < date.max:
        open_window(schedule, max(schedule.start_date, today + timedelta(days=1)))


@transaction.atomic
def save_schedule(
    user: User, values: dict, pk: int | None = None
) -> tuple[RecurringSchedule, bool]:
    lock_user(user)
    if pk is None:
        payload = creation_payload(values)
        previous = RecurringSchedule.objects.filter(
            user=user, request_id=values["request_id"]
        ).first()
        if previous:
            if previous.creation_payload != payload or previous.state == RecurringState.STOPPED:
                raise RecurringConflict()
            return schedules_for(user).get(pk=previous.pk), False
        schedule = RecurringSchedule(
            user=user, request_id=values["request_id"], creation_payload=payload
        )
    else:
        schedule = get_object_or_404(schedules_for(user), pk=pk)
        check_version(schedule, values["version"])
        if schedule.state == RecurringState.STOPPED:
            raise ValidationError({"state": ["Stopped schedules cannot be edited."]})
    account = chosen_account(user, values)
    category = chosen_category(user, values)
    timing_changed = pk is not None and any(
        getattr(schedule, field) != values[field] for field in TIMING_FIELDS
    )
    # A new plan has no start date yet, so its first one always counts as changed.
    start_changed = values["start_date"] != schedule.start_date
    if start_changed and values["start_date"] < account.opening.effective_date:
        raise ValidationError({"start_date": ["Start on or after the account opening date."]})
    today = timing_today(schedule, values["timezone"])
    schedule.timing_boundary = today
    if timing_changed:
        close_future(schedule, today)
    schedule.account = account
    schedule.category = category
    for field in ("name", "kind", "currency", "amount", "note", *TIMING_FIELDS):
        setattr(schedule, field, values[field])
    if pk is not None:
        schedule.version += 1
    schedule.save()
    if pk is None:
        open_window(schedule, schedule.start_date)
    elif timing_changed and schedule.state == RecurringState.ACTIVE:
        resume_after(schedule, today)
    return schedules_for(user).get(pk=schedule.pk), pk is None


@transaction.atomic
def change_state(user: User, pk: int, values: dict) -> RecurringSchedule:
    lock_user(user)
    schedule = get_object_or_404(schedules_for(user), pk=pk)
    check_version(schedule, values["version"])
    target = values["state"]
    allowed = {
        RecurringState.ACTIVE: {RecurringState.PAUSED, RecurringState.STOPPED},
        RecurringState.PAUSED: {RecurringState.ACTIVE, RecurringState.STOPPED},
        RecurringState.STOPPED: set(),
    }
    if target not in allowed[schedule.state]:
        raise ValidationError({"state": ["Choose a valid state change."]})
    uses_archived = schedule.account.archived or (
        schedule.category is not None and schedule.category.archived
    )
    if target == RecurringState.ACTIVE and uses_archived:
        raise ValidationError(
            {"state": ["Choose an active account and category for this plan before resuming it."]}
        )
    if target == RecurringState.STOPPED:
        mark_waiting([schedule], today_in(values["timezone"]))
        if schedule.waiting_count:
            raise ValidationError(
                {"state": ["Confirm or skip this plan's waiting payments before stopping it."]}
            )
    today = timing_today(schedule, values["timezone"])
    schedule.timing_boundary = today
    if schedule.state == RecurringState.ACTIVE:
        close_future(schedule, today)
    schedule.state = target
    if target == RecurringState.ACTIVE:
        resume_after(schedule, today)
    schedule.version += 1
    schedule.save(update_fields=["state", "version", "timing_boundary"])
    return schedule


@transaction.atomic
def resolve(user: User, pk: int, values: dict, skip: bool = False) -> RecurringOutcome:
    lock_user(user)
    schedule = get_object_or_404(schedules_for(user), pk=pk)
    check_version(schedule, values["version"])
    scheduled = values["scheduled_date"]
    today = today_in(values["timezone"])
    if scheduled > today or not any(
        next(dates_from(window.anchor, window.frequency, scheduled, scheduled), None) == scheduled
        for window in schedule.windows.filter(begins__lte=scheduled).filter(
            Q(ends__isnull=True) | Q(ends__gte=scheduled)
        )[:1]
    ):
        raise ValidationError({"scheduled_date": ["Choose a due occurrence of this schedule."]})
    outcome = (
        RecurringOutcome.objects.select_related("transaction")
        .filter(schedule=schedule, scheduled_date=scheduled)
        .first()
    )
    if outcome is None:
        outcome = RecurringOutcome(schedule=schedule, scheduled_date=scheduled)
    elif outcome.skipped or outcome.transaction.deleted_at is None:
        raise RecurringConflict()
    else:
        # This date is settled again now, so the deleted payment must not come back as well:
        # an undo still holding its old version is refused.
        outcome.transaction.version += 1
        outcome.transaction.save(update_fields=["version", "updated_at"])
    entry = None
    if not skip:
        transaction_values = values["transaction"]
        if transaction_values["kind"] not in {"income", "expense"}:
            raise ValidationError({"kind": ["Only income and expenses can recur."]})
        entry, _ = save_transaction(user, {**transaction_values, "request_id": uuid4()})
    outcome.skipped = skip
    outcome.transaction = entry
    outcome.save()
    schedule.version += 1
    schedule.save(update_fields=["version"])
    return outcome


@transaction.atomic
def undo_skip(user: User, pk: int, values: dict) -> RecurringSchedule:
    """Make a date skipped by mistake due again."""
    lock_user(user)
    schedule = get_object_or_404(schedules_for(user), pk=pk)
    check_version(schedule, values["version"])
    skipped = RecurringOutcome.objects.filter(
        schedule=schedule, scheduled_date=values["scheduled_date"], skipped=True
    ).first()
    if skipped is None:
        raise RecurringConflict()
    skipped.delete()
    schedule.version += 1
    schedule.save(update_fields=["version"])
    return schedule
