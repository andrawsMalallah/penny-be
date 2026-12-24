from datetime import UTC, date, datetime
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

from django.db import IntegrityError, transaction
from django.test import TestCase
from rest_framework.test import APIClient

import app.finance.services.recurring as recurring
from app.finance.models import (
    ExpenseCategory,
    MoneyTransaction,
    OpeningBalance,
    RecurringOutcome,
    RecurringSchedule,
    RecurringWindow,
)
from app.finance.services.accounts import save_account
from app.finance.services.ledger import delete_transaction
from app.identity.models import User


class RecurringTests(TestCase):
    def setUp(self) -> None:
        self.user = User.objects.create_user("repeat@example.com", email_verified=True)
        self.other = User.objects.create_user("other-repeat@example.com", email_verified=True)
        self.account = save_account(
            self.user,
            {
                "name": "Wallet",
                "group": None,
                "opening_iqd": Decimal("1000"),
                "opening_usd": Decimal("100"),
            },
        )
        OpeningBalance.objects.filter(account=self.account).update(effective_date=date(2024, 1, 1))
        self.category = ExpenseCategory.objects.create(user=self.user, name_en="Rent")
        self.client = APIClient(enforce_csrf_checks=True)
        self.client.force_login(self.user)
        self.values = {
            "name": "Rent",
            "kind": "expense",
            "account": self.account.pk,
            "category": self.category.pk,
            "currency": "IQD",
            "amount": "25.00",
            "note": "",
            "frequency": "monthly",
            "start_date": "2026-01-31",
            "end_date": None,
            "timezone": "UTC",
        }

    def post(self, suffix: str = "", **values: object):
        token = self.client.get("/api/v1/auth/csrf/").json()["csrf_token"]
        return self.client.post(
            f"/api/v1/recurring/{suffix}", values, format="json", HTTP_X_CSRFTOKEN=token
        )

    def create(self, **changes: object) -> dict:
        response = self.post(**{**self.values, "request_id": str(uuid4()), **changes})
        self.assertEqual(response.status_code, 201, response.json())
        return response.json()

    def test_list_filters_plan_account_category_kind_and_currency(self) -> None:
        plan = self.create()
        self.create(name="Salary", kind="income", category=None, currency="USD")
        filters = {
            "state": "active",
            "search": "ren",
            "account_search": "wal",
            "category_search": "rent",
            "kind": "expense",
            "currency": "IQD",
        }
        response = self.client.get("/api/v1/recurring/", filters)
        self.assertEqual(response.status_code, 200)
        self.assertEqual([row["id"] for row in response.json()["results"]], [plan["id"]])
        for key in ("search", "account_search", "category_search", "kind", "currency"):
            self.assertEqual(
                self.client.get("/api/v1/recurring/", {**filters, key: "missing"}).json()["count"]
                if key in ("search", "account_search", "category_search")
                else self.client.get("/api/v1/recurring/", {**filters, key: "invalid"}).status_code,
                0 if key in ("search", "account_search", "category_search") else 400,
            )

    def test_list_filters_exact_owned_account_and_category_ids(self) -> None:
        plan = self.create()
        foreign_category = ExpenseCategory.objects.create(user=self.other, name_en="Other")
        url = "/api/v1/recurring/"
        response = self.client.get(url, {"account": self.account.pk, "category": self.category.pk})
        self.assertEqual(
            [row["id"] for row in response.json()["results"]],
            [plan["id"]],
        )
        self.assertEqual(self.client.get(url, {"category": foreign_category.pk}).json()["count"], 0)
        self.assertEqual(self.client.get(url, {"account": 0}).status_code, 400)

    def pending(self, schedule: dict, after: str = "") -> dict:
        response = self.client.get(
            f"/api/v1/recurring/{schedule['id']}/pending/",
            {"timezone": "UTC", **({"after": after} if after else {})},
        )
        self.assertEqual(response.status_code, 200, response.json())
        return response.json()

    def update(self, schedule: dict, **changes: object):
        return self.post(
            f"{schedule['id']}/", **{**self.values, "version": schedule["version"], **changes}
        )

    def state(self, schedule: dict, state: str):
        return self.post(
            f"{schedule['id']}/state/", version=schedule["version"], state=state, timezone="UTC"
        )

    def test_delete_stopped_plan_hides_it_and_keeps_outcomes(self) -> None:
        plan = self.create(start_date="9999-01-31")
        self.assertEqual(
            self.post(f"{plan['id']}/delete/", version=plan["version"]).status_code, 400
        )
        outcome = RecurringOutcome.objects.create(
            schedule_id=plan["id"], scheduled_date=date(2026, 1, 31), skipped=True
        )
        stopped = self.state(plan, "stopped").json()
        self.assertEqual(
            self.post(f"{plan['id']}/delete/", version=plan["version"]).status_code, 409
        )
        self.assertEqual(
            self.post(f"{plan['id']}/delete/", version=stopped["version"]).status_code, 204
        )
        self.assertEqual(self.client.get("/api/v1/recurring/?state=all").json()["count"], 0)
        self.assertEqual(self.client.get(f"/api/v1/recurring/{plan['id']}/").status_code, 404)
        self.assertTrue(RecurringOutcome.objects.filter(pk=outcome.pk).exists())
        self.assertTrue(
            RecurringSchedule.objects.filter(pk=plan["id"], deleted_at__isnull=False).exists()
        )

    def resolve(self, schedule: dict, day: str, skip: bool = False, **changes: object):
        values = {"version": schedule["version"], "scheduled_date": day, "timezone": "UTC"}
        if not skip:
            values["transaction"] = {
                "kind": "expense",
                "account": self.account.pk,
                "category": self.category.pk,
                "currency": "IQD",
                "amount": "25.00",
                "date": "2026-03-02",
                "note": "Actual paid date",
                "timezone": "UTC",
                **changes,
            }
        return self.post(f"{schedule['id']}/{'skip' if skip else 'confirm'}/", **values)

    def test_calendar_clamping_and_anchor_preservation(self) -> None:
        self.assertEqual(
            list(
                recurring.dates_from(
                    date(2024, 1, 31), "monthly", date(2024, 1, 1), date(2024, 4, 30)
                )
            ),
            [date(2024, 1, 31), date(2024, 2, 29), date(2024, 3, 31), date(2024, 4, 30)],
        )
        self.assertEqual(
            list(
                recurring.dates_from(
                    date(2024, 2, 29), "yearly", date(2025, 1, 1), date(2028, 3, 1)
                )
            ),
            [date(2025, 2, 28), date(2026, 2, 28), date(2027, 2, 28), date(2028, 2, 29)],
        )
        self.assertEqual(
            list(
                recurring.dates_from(
                    date(2026, 1, 1), "weekly", date(2026, 1, 3), date(2026, 1, 16)
                )
            ),
            [date(2026, 1, 8), date(2026, 1, 15)],
        )
        self.assertEqual(
            list(recurring.dates_from(date.max, "monthly", date.max, date.max)), [date.max]
        )

    @patch("app.finance.services.recurring.today_in", return_value=date(2026, 3, 15))
    def test_reads_are_virtual_bounded_and_do_not_move_money(self, _today) -> None:
        schedule = self.create()
        self.assertEqual(self.pending(schedule)["results"], ["2026-01-31", "2026-02-28"])
        self.assertFalse(RecurringOutcome.objects.exists())
        self.assertFalse(MoneyTransaction.objects.exists())
        self.assertEqual(RecurringWindow.objects.count(), 1)
        self.assertEqual(RecurringSchedule.objects.get().version, 1)
        future = self.create(start_date="2027-01-31")
        self.assertEqual(self.pending(future)["results"], [])

    @patch("app.finance.services.recurring.today_in", return_value=date(2026, 3, 15))
    def test_end_inclusive_and_future_start(self, _today) -> None:
        schedule = self.create(end_date="2026-02-28")
        self.assertEqual(self.pending(schedule)["results"], ["2026-01-31", "2026-02-28"])

    def test_schedule_create_idempotency_and_stale_edits(self) -> None:
        request_id = str(uuid4())
        schedule = self.create(request_id=request_id)
        self.assertEqual(self.post(**{**self.values, "request_id": request_id}).status_code, 200)
        self.assertEqual(
            self.post(**{**self.values, "request_id": request_id, "amount": "26"}).status_code, 409
        )
        self.assertEqual(self.update(schedule, amount="26").status_code, 200)
        self.assertEqual(self.update(schedule, amount="27").status_code, 409)
        self.assertEqual(RecurringSchedule.objects.count(), 1)

    @patch("app.finance.services.recurring.today_in", return_value=date(2026, 3, 15))
    def test_confirm_once_ordinary_transaction_and_delete_reopens_its_date(self, _today) -> None:
        schedule = self.create()
        result = self.resolve(schedule, "2026-01-31")
        self.assertEqual(result.status_code, 200, result.json())
        self.assertEqual(self.resolve(schedule, "2026-01-31").status_code, 409)
        current = self.pending(schedule)["schedule"]
        self.assertEqual(self.resolve(current, "2026-01-31").status_code, 409)
        entry = MoneyTransaction.objects.get()
        self.assertEqual(entry.date, date(2026, 3, 2))
        self.assertEqual(entry.amount, Decimal("25"))
        delete_transaction(self.user, entry.pk, entry.version)
        self.assertEqual(self.pending(schedule)["results"], ["2026-01-31", "2026-02-28"])
        self.assertEqual(RecurringOutcome.objects.count(), 1)

    @patch("app.finance.services.recurring.today_in", return_value=date(2026, 3, 15))
    def test_skip_and_invalid_slots(self, _today) -> None:
        schedule = self.create()
        for day in ("2026-01-30", "2026-03-31", "2025-12-31"):
            self.assertEqual(self.resolve(schedule, day, skip=True).status_code, 400)
        self.assertEqual(self.resolve(schedule, "2026-01-31", skip=True).status_code, 200)
        self.assertEqual(self.pending(schedule)["results"], ["2026-02-28"])
        self.assertFalse(MoneyTransaction.objects.exists())

    @patch("app.finance.services.recurring.today_in", return_value=date(2026, 3, 15))
    def test_failed_confirmation_rolls_back_outcome_version_and_money(self, _today) -> None:
        schedule = self.create()
        for changes in (
            {"amount": "1001"},
            {"date": "2023-12-31"},
            {"date": "9999-12-31"},
            {"kind": "transfer", "category": None, "destination": self.account.pk + 100},
        ):
            self.assertEqual(self.resolve(schedule, "2026-01-31", **changes).status_code, 400)
        self.assertFalse(RecurringOutcome.objects.exists())
        self.assertFalse(MoneyTransaction.objects.exists())
        self.assertEqual(RecurringSchedule.objects.get().version, 1)

    def test_pause_resume_skips_gap_and_stop_is_permanent(self) -> None:
        with patch("app.finance.services.recurring.today_in", return_value=date(2026, 1, 1)):
            schedule = self.create()
        with patch("app.finance.services.recurring.today_in", return_value=date(2026, 2, 15)):
            paused = self.state(schedule, "paused").json()
        with patch("app.finance.services.recurring.today_in", return_value=date(2026, 4, 15)):
            self.assertEqual(self.pending(paused)["results"], ["2026-01-31"])
            resumed = self.state(paused, "active").json()
        with patch("app.finance.services.recurring.today_in", return_value=date(2026, 5, 1)):
            self.assertEqual(self.pending(resumed)["results"], ["2026-01-31", "2026-04-30"])
            for day in ("2026-01-31", "2026-04-30"):
                self.assertEqual(self.resolve(resumed, day, skip=True).status_code, 200)
                resumed["version"] += 1
            stopped = self.state(resumed, "stopped").json()
        with patch("app.finance.services.recurring.today_in", return_value=date(2026, 7, 1)):
            self.assertEqual(self.pending(stopped)["results"], [])
            self.assertEqual(self.state(stopped, "active").status_code, 400)
            self.assertEqual(self.update(stopped).status_code, 400)

    def test_plan_with_unanswered_dates_cannot_be_stopped(self) -> None:
        refusal = {"state": ["Confirm or skip this plan's waiting payments before stopping it."]}
        with patch("app.finance.services.recurring.today_in", return_value=date(2026, 3, 1)):
            plan = self.create()  # Due on 31 January and 28 February.
            self.assertEqual(self.pending(plan)["results"], ["2026-01-31", "2026-02-28"])
            refused = self.state(plan, "stopped")
            self.assertEqual((refused.status_code, refused.json()), (400, refusal))
            # Pausing first is not a way around the rule.
            plan = self.state(plan, "paused").json()
            self.assertEqual(self.state(plan, "stopped").json(), refusal)
            self.assertEqual(self.resolve(plan, "2026-01-31").status_code, 200)
            plan["version"] += 1
            self.assertEqual(self.pending(plan)["results"], ["2026-02-28"])
            self.assertEqual(self.state(plan, "stopped").json(), refusal)
            self.assertEqual(self.resolve(plan, "2026-02-28", skip=True).status_code, 200)
            plan["version"] += 1
            self.assertEqual(self.pending(plan)["results"], [])
            self.assertEqual(self.state(plan, "stopped").status_code, 200)

    def test_timing_edit_preserves_pending_and_details_update_without_money(self) -> None:
        with patch("app.finance.services.recurring.today_in", return_value=date(2026, 1, 1)):
            schedule = self.create()
        with patch("app.finance.services.recurring.today_in", return_value=date(2026, 3, 15)):
            edited = self.update(
                schedule, frequency="weekly", start_date="2026-03-01", amount="40"
            ).json()
        with patch("app.finance.services.recurring.today_in", return_value=date(2026, 3, 30)):
            report = self.pending(edited)
            self.assertEqual(
                report["results"], ["2026-01-31", "2026-02-28", "2026-03-22", "2026-03-29"]
            )
            self.assertEqual(report["schedule"]["amount"], "40.00")
        self.assertFalse(MoneyTransaction.objects.exists())

    def test_timezone_rewind_does_not_overlap_timing_windows(self) -> None:
        with patch("app.finance.services.recurring.today_in", return_value=date(2026, 1, 1)):
            schedule = self.create()
        with patch("app.finance.services.recurring.today_in", return_value=date(2026, 2, 1)):
            paused = self.state(schedule, "paused").json()
        with patch("app.finance.services.recurring.today_in", return_value=date(2026, 1, 31)):
            resumed = self.state(paused, "active").json()
        with patch("app.finance.services.recurring.today_in", return_value=date(2026, 3, 1)):
            self.assertEqual(self.pending(resumed)["results"], ["2026-01-31", "2026-02-28"])

    def test_privacy_csrf_verified_user_and_foreign_references(self) -> None:
        schedule = self.create()
        self.client.force_login(self.other)
        self.assertEqual(self.client.get("/api/v1/recurring/").json()["count"], 0)
        self.assertEqual(self.client.get(f"/api/v1/recurring/{schedule['id']}/").status_code, 404)
        self.assertEqual(self.update(schedule).status_code, 404)
        self.assertEqual(self.state(schedule, "paused").status_code, 404)
        self.assertEqual(self.resolve(schedule, "2026-01-31", skip=True).status_code, 404)
        self.assertEqual(self.post(**{**self.values, "request_id": str(uuid4())}).status_code, 404)
        self.client.cookies.clear()
        self.client.force_login(self.user)
        self.assertEqual(self.client.post("/api/v1/recurring/", {}, format="json").status_code, 403)
        self.user.email_verified = False
        self.user.save(update_fields=["email_verified"])
        self.assertEqual(self.client.get("/api/v1/recurring/").status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get("/api/v1/recurring/").status_code, 403)

    def test_invalid_inputs_and_archived_references(self) -> None:
        for changes in (
            {"amount": "0"},
            {"amount": 25},
            {"amount": "0.001"},
            {"kind": "transfer"},
            {"frequency": "daily"},
            {"end_date": "2025-01-01"},
            {"start_date": "2023-01-01"},
            {"timezone": "bad"},
            {"user": self.other.pk},
            {"category": None},
        ):
            self.assertEqual(
                self.post(**{**self.values, "request_id": str(uuid4()), **changes}).status_code, 400
            )
        schedule = self.create()
        self.account.archived = True
        self.account.save(update_fields=["archived"])
        self.assertEqual(self.post(**{**self.values, "request_id": str(uuid4())}).status_code, 400)
        self.assertEqual(self.update(schedule, amount="30").status_code, 400)
        self.assertEqual(self.resolve(schedule, "2026-01-31").status_code, 400)

    def waiting(self, zone: str = "UTC") -> dict:
        response = self.client.get("/api/v1/recurring/waiting/", {"timezone": zone})
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def waiting_dates(self) -> list[tuple[str, str]]:
        return [(plan["name"], plan["waiting_since"]) for plan in self.waiting()["results"]]

    @patch("app.finance.services.recurring.today_in", return_value=date(2026, 3, 1))
    def test_waiting_plans_show_their_oldest_unanswered_date(self, _today) -> None:
        self.assertEqual(self.waiting(), {"count": 0, "results": []})
        self.create(name="Gym", frequency="weekly", start_date="2026-02-26")
        self.create(name="Later", start_date="2026-03-02")
        plan = self.create()  # Due on 31 January and 28 February.
        self.assertEqual(self.waiting_dates(), [("Rent", "2026-01-31"), ("Gym", "2026-02-26")])
        self.assertEqual(self.resolve(plan, "2026-01-31", skip=True).status_code, 200)
        self.assertEqual(self.waiting_dates(), [("Gym", "2026-02-26"), ("Rent", "2026-02-28")])
        plan["version"] = 2
        self.assertEqual(self.resolve(plan, "2026-02-28", skip=True).status_code, 200)
        self.assertEqual(self.waiting_dates(), [("Gym", "2026-02-26")])
        undone = self.post(
            f"{plan['id']}/undo-skip/", version=3, scheduled_date="2026-02-28", timezone="UTC"
        )
        self.assertEqual(undone.status_code, 200)
        self.assertEqual(self.waiting_dates(), [("Gym", "2026-02-26"), ("Rent", "2026-02-28")])

    @patch("app.finance.services.recurring.today_in", return_value=date(2026, 3, 15))
    def test_plan_waits_again_when_the_recorded_payment_is_deleted(self, _today) -> None:
        plan = self.create(start_date="2026-02-28")
        self.assertEqual(self.resolve(plan, "2026-02-28").status_code, 200)
        self.assertEqual(self.waiting()["count"], 0)
        entry = MoneyTransaction.objects.get()
        delete_transaction(self.user, entry.pk, entry.version)
        self.assertEqual(self.waiting_dates(), [("Rent", "2026-02-28")])

    @patch("app.finance.services.recurring.today_in", return_value=date(2026, 2, 1))
    def test_waiting_keeps_paused_plans_and_leaves_out_stopped_ones(self, _today) -> None:
        paused = self.create(name="Paused")
        self.assertEqual(self.state(paused, "paused").status_code, 200)
        stopped = self.create(name="Stopped")
        self.assertEqual(self.resolve(stopped, "2026-01-31").status_code, 200)
        stopped["version"] += 1
        self.assertEqual(self.state(stopped, "stopped").status_code, 200)
        # Its recorded payment is deleted, but a stopped plan asks for nothing any more.
        entry = MoneyTransaction.objects.get()
        delete_transaction(self.user, entry.pk, entry.version)
        self.assertEqual(self.waiting_dates(), [("Paused", "2026-01-31")])
        self.client.force_login(self.other)
        self.assertEqual(self.waiting()["count"], 0)

    def test_waiting_is_bounded_and_uses_the_device_day(self) -> None:
        for index in range(7):
            self.create(name=f"Plan {index}", start_date="2026-02-01")
        # 22:00 on 31 January in UTC is already February in Baghdad.
        now = datetime(2026, 1, 31, 22, tzinfo=UTC)
        with patch("app.finance.services.ledger.timezone.now", return_value=now):
            self.assertEqual(self.waiting("UTC")["count"], 0)
            baghdad = self.waiting("Asia/Baghdad")
        self.assertEqual((baghdad["count"], len(baghdad["results"])), (7, 5))
        with self.assertNumQueries(3):
            self.assertEqual(len(recurring.waiting_plans(self.user, date(2026, 2, 1))), 7)
        self.assertEqual(self.client.get("/api/v1/recurring/waiting/").status_code, 400)
        self.client.logout()
        self.assertEqual(self.client.get("/api/v1/recurring/waiting/").status_code, 403)

    def test_list_puts_plans_with_the_most_waiting_payments_first(self) -> None:
        def listed(**filters: object) -> list[tuple[str, int, str | None]]:
            response = self.client.get("/api/v1/recurring/", {"timezone": "UTC", **filters})
            self.assertEqual(response.status_code, 200, response.content)
            return [
                (plan["name"], plan["waiting_count"], plan["waiting_since"])
                for plan in response.json()["results"]
            ]

        with patch("app.finance.services.recurring.today_in", return_value=date(2026, 3, 1)):
            self.create(name="Answered later", start_date="2026-03-02")
            self.create(name="Bills")  # Due on 31 January and 28 February.
            gym = self.create(name="Gym", frequency="weekly", start_date="2026-02-01")
            self.create(name="Rent")
            weekly = ("Gym", 5, "2026-02-01")
            monthly = [("Bills", 2, "2026-01-31"), ("Rent", 2, "2026-01-31")]
            self.assertEqual(listed(), [weekly, *monthly, ("Answered later", 0, None)])
            for day in ("2026-02-01", "2026-02-08", "2026-02-15", "2026-02-22"):
                self.assertEqual(self.resolve(gym, day, skip=True).status_code, 200)
                gym["version"] += 1
            self.assertEqual(listed(search="g"), [("Gym", 1, "2026-03-01")])
            self.assertEqual(self.state(gym, "paused").status_code, 200)
            self.assertEqual(listed(state="paused"), [("Gym", 1, "2026-03-01")])
            self.create(name="Ancient", frequency="weekly", start_date="2024-01-01")
            self.assertEqual(listed()[0], ("Ancient", 100, "2024-01-01"))
            with self.assertNumQueries(3):
                recurring.most_waiting_first(recurring.schedules_for(self.user), date(2026, 3, 1))
        self.assertEqual(
            self.client.get("/api/v1/recurring/", {"timezone": "bad"}).status_code, 400
        )

    def test_long_backlog_paging_and_resolved_scan_bounds(self) -> None:
        schedule = self.create(start_date="2024-01-01", frequency="weekly")
        model = RecurringSchedule.objects.get(pk=schedule["id"])
        with self.assertNumQueries(2):
            first = recurring.pending(model, date(2026, 1, 1))
        self.assertEqual(len(first["results"]), 10)
        second = recurring.pending(
            model, date(2026, 1, 1), date.fromisoformat(first["next_cursor"])
        )
        self.assertTrue(set(first["results"]).isdisjoint(second["results"]))
        dates = list(
            recurring.dates_from(date(2024, 1, 1), "weekly", date(2024, 1, 1), date(2025, 12, 31))
        )[:100]
        RecurringOutcome.objects.bulk_create(
            [RecurringOutcome(schedule=model, scheduled_date=day, skipped=True) for day in dates]
        )
        scanned = recurring.pending(model, date(2026, 1, 1))
        self.assertEqual(scanned["results"], [])
        self.assertEqual(scanned["next_cursor"], dates[-1].isoformat())
        self.assertTrue(recurring.pending(model, date(2026, 1, 1), dates[-1])["results"])

    def test_schedule_list_pagination_and_no_private_payload(self) -> None:
        for index in range(31):
            self.create(name=f"Schedule {index}")
        response = self.client.get("/api/v1/recurring/").json()
        self.assertEqual(response["count"], 31)
        self.assertEqual(len(response["results"]), 10)
        self.assertNotIn("creation_payload", response["results"][0])
        self.assertNotIn("request_id", response["results"][0])

    def test_database_integrity_and_device_today(self) -> None:
        schedule = self.create()
        with self.assertRaises(IntegrityError), transaction.atomic():
            RecurringOutcome.objects.create(
                schedule_id=schedule["id"], scheduled_date=date(2026, 1, 31), skipped=False
            )
        with patch(
            "app.finance.services.recurring.timezone.now",
            return_value=datetime(2026, 1, 1, 22, tzinfo=UTC),
        ):
            self.assertEqual(recurring.today_in("Asia/Baghdad"), date(2026, 1, 2))
