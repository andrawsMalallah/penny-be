"""Archived records stay readable, and nothing can change them until they are restored."""

from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

from django.test import TestCase
from rest_framework.response import Response
from rest_framework.test import APIClient

from app.finance.models import (
    Account,
    AccountGroup,
    ExpenseCategory,
    MoneyTransaction,
    OpeningBalance,
)
from app.finance.services.accounts import accounts_for, save_account
from app.finance.services.ledger import today_in
from app.identity.models import User, UserSettings

LOCKED = "This account is archived. Restore it before changing its records."


class FinanceRulesTestCase(TestCase):
    def setUp(self) -> None:
        self.user = User.objects.create_user(
            "archive@example.com", email_verified=True, language="en", timezone="UTC"
        )
        self.other = User.objects.create_user("archive-other@example.com", email_verified=True)
        UserSettings.objects.create(user=self.user, exchange_rate=Decimal("1000"))
        self.today = today_in("UTC")
        self.old = self.account("Old", "100")
        self.main = self.account("Main", "100")
        self.category = ExpenseCategory.objects.create(user=self.user, name_en="Food")
        self.client = APIClient(enforce_csrf_checks=True)
        self.client.force_login(self.user)

    def account(self, name: str, iqd: str = "0", **values: object) -> Account:
        account = save_account(
            self.user,
            {
                "name": name,
                "group": None,
                "opening_iqd": Decimal(iqd),
                "opening_usd": Decimal("0"),
                **values,
            },
        )
        OpeningBalance.objects.filter(account=account).update(
            effective_date=self.today - timedelta(days=60)
        )
        return account

    def post(self, path: str, **values: object) -> Response:
        token = self.client.get("/api/v1/auth/csrf/").json()["csrf_token"]
        return self.client.post(f"/api/v1/{path}", values, format="json", HTTP_X_CSRFTOKEN=token)

    def saved(self, path: str, **values: object) -> dict:
        response = self.post(path, **values)
        self.assertIn(response.status_code, {200, 201}, response.content)
        return response.json()

    def entry_values(self, **values: object) -> dict:
        return {
            "account": self.old.pk,
            "category": None,
            "kind": "income",
            "currency": "IQD",
            "amount": "10.00",
            "date": self.today.isoformat(),
            "note": "",
            "timezone": "UTC",
            **values,
        }

    def entry(self, **values: object) -> dict:
        return self.saved("transactions/", request_id=str(uuid4()), **self.entry_values(**values))

    def expense(self, **values: object) -> dict:
        return self.entry(kind="expense", category=self.category.pk, **values)

    def debt_values(self, **values: object) -> dict:
        return {
            "person": None,
            "person_name": "Ali",
            "direction": "owed_to_me",
            "origin": "movement",
            "account": self.old.pk,
            "currency": "IQD",
            "amount": "40.00",
            "date": self.today.isoformat(),
            "note": "",
            "timezone": "UTC",
            **values,
        }

    def debt(self, **values: object) -> dict:
        return self.saved("debts/", request_id=str(uuid4()), **self.debt_values(**values))

    def repayment_values(self, **values: object) -> dict:
        return {
            "account": self.old.pk,
            "amount": "15.00",
            "date": self.today.isoformat(),
            "note": "",
            "timezone": "UTC",
            **values,
        }

    def repay(self, debt: dict, **values: object) -> dict:
        return self.saved(
            f"debts/{debt['id']}/repayments/",
            request_id=str(uuid4()),
            **self.repayment_values(**values),
        )

    def plan_values(self, **values: object) -> dict:
        return {
            "name": "Rent",
            "kind": "expense",
            "account": self.old.pk,
            "category": self.category.pk,
            "currency": "IQD",
            "amount": "5.00",
            "note": "",
            "frequency": "weekly",
            "start_date": (self.today - timedelta(days=7)).isoformat(),
            "end_date": None,
            "timezone": "UTC",
            **values,
        }

    def plan(self, **values: object) -> dict:
        return self.saved("recurring/", request_id=str(uuid4()), **self.plan_values(**values))

    def balance(self, account: Account) -> Decimal:
        return accounts_for(self.user).get(pk=account.pk).balance_iqd

    def archive_directly(self, *accounts: Account) -> None:
        """Accounts archived before the emptiness rule may still hold money and links."""
        Account.objects.filter(pk__in=[account.pk for account in accounts]).update(archived=True)


class LockedAccountTests(FinanceRulesTestCase):
    def assert_locked(self, response: Response) -> None:
        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(response.json(), {"account": [LOCKED]})

    def test_entries_of_an_archived_account_cannot_be_changed_or_deleted(self) -> None:
        entries = {
            "income": self.entry(),
            "expense": self.expense(),
            "transfer out": self.entry(kind="transfer", destination=self.main.pk),
            "transfer in": self.entry(
                kind="transfer", account=self.main.pk, destination=self.old.pk
            ),
            "exchange": self.entry(
                kind="exchange", amount="50.00", exchange_rate="1000", received_amount="0.05"
            ),
        }
        self.archive_directly(self.old)
        before = self.balance(self.old), self.balance(self.main)
        for name, entry in entries.items():
            values = {
                field: entry[field]
                for field in (
                    "account",
                    "destination",
                    "category",
                    "kind",
                    "currency",
                    "amount",
                    "exchange_rate",
                    "received_amount",
                    "date",
                    "version",
                )
            }
            path = f"transactions/{entry['id']}/"
            with self.subTest(entry=name):
                self.assert_locked(self.post(path, **values, note="New", timezone="UTC"))
                self.assert_locked(self.post(f"{path}delete/", version=entry["version"]))
        self.assertEqual((self.balance(self.old), self.balance(self.main)), before)
        listed = self.client.get("/api/v1/transactions/", {"account": self.old.pk}).json()
        self.assertEqual(listed["count"], len(entries))

    def test_expense_cannot_be_moved_out_of_an_archived_account(self) -> None:
        entry = self.expense()
        self.archive_directly(self.old)
        values = self.entry_values(
            kind="expense", category=self.category.pk, account=self.main.pk, version=1
        )
        self.assert_locked(self.post(f"transactions/{entry['id']}/", **values))
        self.assertEqual(self.balance(self.main), Decimal("100"))

    def test_debt_money_of_an_archived_account_is_locked(self) -> None:
        debt, untouched = self.debt(), self.debt(person_name="Sara")
        payment = self.repay(debt)
        elsewhere = self.repay(debt, account=self.main.pk, amount="5.00")
        self.archive_directly(self.old)
        before = self.balance(self.old)
        repayment = f"debts/{debt['id']}/repayments/{payment['id']}/"
        self.assert_locked(self.post(repayment, **self.repayment_values(version=1)))
        self.assert_locked(
            self.post(repayment, **self.repayment_values(version=1, account=self.main.pk))
        )
        self.assert_locked(self.post(f"{repayment}delete/", version=1))
        path = f"debts/{untouched['id']}/"
        for changes in (
            {"note": "New"},
            {"account": self.main.pk},
            {"origin": "existing", "account": None},
        ):
            with self.subTest(changes=changes):
                values = self.debt_values(person_name="Sara", version=1, **changes)
                self.assert_locked(self.post(path, **values))
        self.assert_locked(self.post(f"{path}delete/", version=1))
        self.assertEqual(self.balance(self.old), before)
        # The debt itself is still open, so it can be repaid through an active account.
        self.repay(untouched, account=self.main.pk)
        # Money already repaid stays recorded, or a settled debt would open again.
        self.assert_locked(
            self.post(f"debts/{debt['id']}/repayments/{elsewhere['id']}/delete/", version=1)
        )

    def test_restoring_the_account_unlocks_its_records(self) -> None:
        entry = self.expense()
        self.archive_directly(self.old)
        self.saved(f"accounts/{self.old.pk}/archive/", archived=False)
        self.assertEqual(
            self.post(f"transactions/{entry['id']}/delete/", version=1).status_code, 204
        )

    def test_recurring_plan_cannot_keep_using_archived_records(self) -> None:
        plan = self.plan()
        self.archive_directly(self.old)
        path = f"recurring/{plan['id']}/"
        self.assertEqual(self.post(path, **self.plan_values(version=1)).status_code, 400)
        paused = self.saved(f"{path}state/", state="paused", version=1, timezone="UTC")
        resume = {"state": "active", "timezone": "UTC"}
        refused = self.post(f"{path}state/", version=paused["version"], **resume)
        self.assertEqual(refused.status_code, 400)
        self.assertIn("active account and category", refused.json()["state"][0])
        moved = self.saved(
            path, **self.plan_values(version=paused["version"], account=self.main.pk)
        )
        self.saved(f"{path}state/", version=moved["version"], **resume)


class ArchiveAccountTests(FinanceRulesTestCase):
    def blockers(self, account: Account) -> dict:
        response = self.client.get(f"/api/v1/accounts/{account.pk}/archive/")
        self.assertEqual(response.status_code, 200)
        return response.json()

    def archive(self, account: Account) -> Response:
        return self.post(f"accounts/{account.pk}/archive/", archived=True)

    def test_money_in_either_currency_blocks_archiving(self) -> None:
        dollars = self.account("Dollars", opening_usd=Decimal("0.01"))
        for account, field, amount in (
            (self.old, "balance_iqd", "100.00"),
            (dollars, "balance_usd", "0.01"),
        ):
            with self.subTest(field=field):
                self.assertEqual(self.blockers(account)[field], amount)
                response = self.archive(account)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(list(response.json()), ["balance"])
                self.assertFalse(Account.objects.get(pk=account.pk).archived)

    def test_unfinished_recurring_plans_block_archiving_by_name(self) -> None:
        empty = self.account("Empty")
        # Not due yet, so nothing has to be answered before stopping them.
        tomorrow = (self.today + timedelta(days=1)).isoformat()
        first = self.plan(account=empty.pk, start_date=tomorrow)
        second = self.plan(
            account=empty.pk, name="Salary", kind="income", category=None, start_date=tomorrow
        )
        self.saved(f"recurring/{second['id']}/state/", state="paused", version=1, timezone="UTC")
        self.assertEqual(self.blockers(empty)["plans"], ["Rent", "Salary"])
        self.assertEqual(self.blockers(empty)["plan_count"], 2)
        self.assertEqual(list(self.archive(empty).json()), ["plans"])
        for plan, version in ((first, 1), (second, 2)):
            self.saved(
                f"recurring/{plan['id']}/state/", state="stopped", version=version, timezone="UTC"
            )
        self.assertEqual(self.archive(empty).status_code, 200)

    def test_unsettled_debts_block_archiving_by_person(self) -> None:
        empty = self.account("Empty", "40")
        debt = self.debt(account=empty.pk)
        self.assertEqual(self.blockers(empty)["debts"], ["Ali"])
        self.assertEqual(list(self.archive(empty).json()), ["debts"])
        self.repay(debt, account=self.main.pk, amount="40.00")
        self.assertEqual(self.blockers(empty)["debt_count"], 0)
        self.assertEqual(self.archive(empty).status_code, 200)

    def test_every_blocker_is_reported_together_and_names_are_bounded(self) -> None:
        for number in range(7):
            self.plan(name=f"Plan {number}")
        self.debt()
        self.assertEqual(set(self.archive(self.old).json()), {"balance", "plans", "debts"})
        self.assertEqual(len(self.blockers(self.old)["plans"]), 5)
        self.assertEqual(self.blockers(self.old)["plan_count"], 7)

    def test_empty_account_archives_with_its_history_and_repeats_safely(self) -> None:
        self.expense(amount="100.00")
        for _ in range(2):
            self.assertEqual(self.archive(self.old).status_code, 200)
        history = self.client.get("/api/v1/transactions/", {"account": self.old.pk}).json()
        self.assertEqual(history["count"], 1)
        self.assertTrue(history["results"][0]["account_archived"])

    def test_blockers_are_private_and_accounts_cannot_be_deleted(self) -> None:
        self.assertEqual(self.post(f"accounts/{self.old.pk}/delete/").status_code, 404)
        self.client.force_login(self.other)
        path = f"/api/v1/accounts/{self.old.pk}/archive/"
        self.assertEqual(self.client.get(path).status_code, 404)

    def test_restoring_an_account_also_restores_its_archived_group(self) -> None:
        group = AccountGroup.objects.create(user=self.user, name="Cash", archived=True)
        Account.objects.filter(pk=self.old.pk).update(group=group, archived=True)
        listed = self.client.get("/api/v1/accounts/?archived=true").json()["results"][0]
        self.assertTrue(listed["group_archived"])
        self.saved(f"accounts/{self.old.pk}/archive/", archived=False)
        group.refresh_from_db()
        self.assertFalse(group.archived)

    def test_overview_total_names_money_left_in_archived_accounts(self) -> None:
        self.archive_directly(self.old)
        current = self.client.get("/api/v1/analytics/?period=this_month&timezone=UTC").json()[
            "current"
        ]
        self.assertEqual(current["IQD"]["held"], "200.00")
        self.assertEqual(current["IQD"]["archived"], "100.00")
        self.assertEqual(current["USD"]["archived"], "0.00")


class UndoDeleteTests(FinanceRulesTestCase):
    def test_deleted_entry_comes_back_once(self) -> None:
        entry = self.expense(amount="30.00")
        path = f"transactions/{entry['id']}/"
        self.assertEqual(self.post(f"{path}undo-delete/", version=1).status_code, 404)
        self.post(f"{path}delete/", version=1)
        self.assertEqual(self.balance(self.old), Decimal("100"))
        self.assertEqual(self.post(f"{path}undo-delete/", version=1).status_code, 409)
        self.assertEqual(self.saved(f"{path}undo-delete/", version=2)["version"], 3)
        self.assertEqual(self.balance(self.old), Decimal("70"))
        self.assertEqual(self.post(f"{path}undo-delete/", version=3).status_code, 404)

    def test_undo_respects_balances_archiving_and_ownership(self) -> None:
        entry = self.expense(amount="80.00")
        path = f"transactions/{entry['id']}/"
        self.post(f"{path}delete/", version=1)
        spent = self.expense(amount="90.00")
        self.assertEqual(self.post(f"{path}undo-delete/", version=2).status_code, 400)
        self.post(f"transactions/{spent['id']}/delete/", version=1)
        self.archive_directly(self.old)
        self.assertEqual(self.post(f"{path}undo-delete/", version=2).json(), {"account": [LOCKED]})
        self.client.force_login(self.other)
        self.assertEqual(self.post(f"{path}undo-delete/", version=2).status_code, 404)
        self.assertIsNotNone(MoneyTransaction.objects.get(pk=entry["id"]).deleted_at)

    def test_deleted_debt_and_repayment_come_back(self) -> None:
        debt = self.debt()
        payment = self.repay(debt)
        repayment = f"debts/{debt['id']}/repayments/{payment['id']}/"
        self.post(f"{repayment}delete/", version=1)
        self.assertEqual(self.balance(self.old), Decimal("60"))
        # The general entry route must not bypass the debt rules.
        self.assertEqual(
            self.post(f"transactions/{payment['id']}/undo-delete/", version=2).status_code, 404
        )
        self.saved(f"{repayment}undo-delete/", version=2)
        self.assertEqual(self.balance(self.old), Decimal("75"))
        self.post(f"{repayment}delete/", version=3)
        current = self.client.get(f"/api/v1/debts/{debt['id']}/").json()
        path = f"debts/{debt['id']}/"
        self.post(f"{path}delete/", version=current["version"])
        self.assertEqual(self.balance(self.old), Decimal("100"))
        self.assertEqual(
            self.post(f"{path}undo-delete/", version=current["version"]).status_code, 409
        )
        restored = self.saved(f"{path}undo-delete/", version=current["version"] + 1)
        self.assertEqual(restored["remaining"], "40.00")
        self.assertEqual(self.balance(self.old), Decimal("60"))

    def test_repayment_cannot_come_back_when_the_debt_no_longer_fits(self) -> None:
        debt = self.debt()
        payment = self.repay(debt)
        repayment = f"debts/{debt['id']}/repayments/{payment['id']}/"
        self.post(f"{repayment}delete/", version=1)
        later = self.repay(debt, amount="30.00")
        self.assertEqual(self.post(f"{repayment}undo-delete/", version=2).status_code, 400)
        self.post(f"debts/{debt['id']}/repayments/{later['id']}/delete/", version=1)
        current = self.client.get(f"/api/v1/debts/{debt['id']}/").json()
        self.saved(
            f"debts/{debt['id']}/",
            **self.debt_values(direction="i_owe", version=current["version"]),
        )
        self.assertEqual(self.post(f"{repayment}undo-delete/", version=2).status_code, 409)

    def test_deleting_a_recorded_payment_makes_its_date_due_again(self) -> None:
        plan = self.plan()
        due = plan["start_date"]
        path = f"recurring/{plan['id']}/"

        def due_dates() -> list[str]:
            return self.client.get(f"/api/v1/{path}pending/?timezone=UTC").json()["results"]

        def record(version: int) -> Response:
            transaction = self.entry_values(
                kind="expense", category=self.category.pk, amount="5.00", date=due
            )
            return self.post(
                f"{path}confirm/",
                version=version,
                scheduled_date=due,
                timezone="UTC",
                transaction=transaction,
            )

        entry = record(1).json()["transaction"]
        self.assertNotIn(due, due_dates())
        self.post(f"transactions/{entry}/delete/", version=1)
        self.assertIn(due, due_dates())
        self.saved(f"transactions/{entry}/undo-delete/", version=2)
        self.assertNotIn(due, due_dates())
        self.assertEqual(record(2).status_code, 409)
        self.post(f"transactions/{entry}/delete/", version=3)
        self.assertNotEqual(record(2).json()["transaction"], entry)
        self.assertNotIn(due, due_dates())
        self.assertEqual(self.balance(self.old), Decimal("95"))


class OpeningCorrectionTests(FinanceRulesTestCase):
    def edit(self, version: int = 1, **values: object) -> Response:
        return self.post(
            f"accounts/{self.old.pk}/",
            name="Old",
            group=None,
            target_version=version,
            timezone="UTC",
            **values,
        )

    def test_opening_money_can_be_corrected_without_counting_as_income(self) -> None:
        self.expense(amount="60.00")
        changed = self.edit(opening_iqd="250.00", opening_usd="5.00").json()
        self.assertEqual((changed["balance_iqd"], changed["balance_usd"]), ("190.00", "5.00"))
        self.assertEqual(changed["target_version"], 2)
        self.assertEqual(self.edit(opening_iqd="300.00").status_code, 409)
        self.assertEqual(self.edit(version=2, opening_iqd="59.99").status_code, 400)
        self.assertEqual(self.balance(self.old), Decimal("190"))
        unversioned = self.post(
            f"accounts/{self.old.pk}/", name="Old", group=None, opening_iqd="1.00"
        )
        self.assertEqual(unversioned.status_code, 400)

    def test_opening_date_can_move_but_not_past_the_first_entry_or_today(self) -> None:
        earlier = self.today - timedelta(days=90)
        self.entry(date=(self.today - timedelta(days=10)).isoformat())
        for refused in (self.today - timedelta(days=9), self.today + timedelta(days=1)):
            with self.subTest(date=refused):
                response = self.edit(opening_date=refused.isoformat())
                self.assertEqual(list(response.json()), ["opening_date"])
        changed = self.edit(opening_date=earlier.isoformat()).json()
        self.assertEqual(changed["opening"]["effective_date"], earlier.isoformat())
        self.entry(date=earlier.isoformat())

    def test_new_account_can_open_in_the_past_but_not_the_future(self) -> None:
        values = {
            "group": None,
            "opening_iqd": "10.00",
            "opening_usd": "0.00",
            "timezone": "UTC",
        }
        yesterday = self.today - timedelta(days=1)
        created = self.saved("accounts/", name="New", opening_date=yesterday.isoformat(), **values)
        self.assertEqual(created["opening"]["effective_date"], yesterday.isoformat())
        self.entry(account=created["id"], date=yesterday.isoformat())
        tomorrow = (self.today + timedelta(days=1)).isoformat()
        refused = self.post("accounts/", name="Future", opening_date=tomorrow, **values)
        self.assertEqual(refused.status_code, 400)
        self.assertFalse(Account.objects.filter(name="Future").exists())


class GroupAndCategoryRuleTests(FinanceRulesTestCase):
    def budget(self, version: int = 0, **values: object) -> Response:
        return self.post(
            f"budgets/{self.category.pk}/",
            **{
                "month": self.today.isoformat()[:7],
                "scope": "future",
                "version": version,
                "limit_iqd": "50.00",
                "limit_usd": None,
                **values,
            },
        )

    def archive_category(self) -> Response:
        return self.post(f"expense-categories/{self.category.pk}/archive/", archived=True)

    def test_archived_group_is_locked(self) -> None:
        group = AccountGroup.objects.create(user=self.user, name="Cash")
        path = f"account-groups/{group.pk}/"
        self.saved(f"{path}archive/", archived=True)
        self.assertEqual(self.post(path, name="Renamed").status_code, 400)
        self.saved(f"{path}archive/", archived=False)
        self.saved(path, name="Renamed")

    def test_groups_and_categories_can_only_be_archived(self) -> None:
        group = AccountGroup.objects.create(user=self.user, name="Unused", archived=True)
        for path in (f"account-groups/{group.pk}/", f"expense-categories/{self.category.pk}/"):
            with self.subTest(path=path):
                self.assertEqual(self.post(f"{path}delete/").status_code, 404)

    def test_plans_and_budgets_block_archiving_a_category(self) -> None:
        plan = self.plan(start_date=(self.today + timedelta(days=1)).isoformat())
        self.assertEqual(self.budget().status_code, 200)
        path = f"expense-categories/{self.category.pk}/archive/"
        self.assertEqual(
            self.client.get(f"/api/v1/{path}").json(),
            {"plan_count": 1, "plans": ["Rent"], "has_budget": True},
        )
        self.assertEqual(set(self.archive_category().json()), {"plans", "budget"})
        self.saved(f"recurring/{plan['id']}/state/", state="stopped", version=1, timezone="UTC")
        month = self.today.isoformat()[:7]
        self.post(f"budgets/{self.category.pk}/delete/", month=month, version=1)
        self.assertEqual(self.archive_category().status_code, 200)
        self.assertIn("Restore this category", self.budget(version=2).json()["category"][0])

    def test_archived_category_keeps_its_past_budgets(self) -> None:
        self.budget(month="2020-01", scope="month")
        self.assertEqual(self.archive_category().status_code, 200)
        path = f"budgets/{self.category.pk}/delete/"
        refused = self.post(path, month="2020-01", version=1)
        self.assertEqual(refused.status_code, 400)
        self.assertIn("Restore this category", refused.json()["category"][0])

    def test_past_budget_does_not_block_but_a_later_one_does(self) -> None:
        self.budget(month="2020-01", scope="month")
        later = f"{self.today.year + 1}-01"
        self.budget(version=1, month=later, scope="month")
        self.assertEqual(list(self.archive_category().json()), ["budget"])
        self.post(f"budgets/{self.category.pk}/delete/", month=later, version=2)
        self.assertEqual(self.archive_category().status_code, 200)
