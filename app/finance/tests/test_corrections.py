"""Undoing, renaming and correcting records never leaves them contradicting each other."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

from rest_framework.response import Response

from app.finance.api.debt_serializers import DebtPersonSerializer
from app.finance.models import DebtPerson, MoneyTransaction, RecurringOutcome
from app.finance.services.debts import people_for
from app.finance.tests.test_archiving import LOCKED, FinanceRulesTestCase

TOO_OLD = "This record is from before the account's opening date. Move the opening date back first."


class UndoTests(FinanceRulesTestCase):
    def day(self, days_ago: int) -> str:
        return (self.today - timedelta(days=days_ago)).isoformat()

    def move_opening(self, account_id: int, days_ago: int) -> Response:
        account = self.client.get(f"/api/v1/accounts/{account_id}/").json()
        return self.post(
            f"accounts/{account_id}/",
            name=account["name"],
            group=None,
            opening_date=self.day(days_ago),
            target_version=account["target_version"],
            timezone="UTC",
        )

    def test_undo_respects_a_corrected_opening_date(self) -> None:
        entry = self.entry(date=self.day(30))
        transfer = self.entry(
            kind="transfer", account=self.main.pk, destination=self.old.pk, date=self.day(30)
        )
        debt = self.debt(date=self.day(30), amount="10.00")
        paths = [
            f"transactions/{entry['id']}",
            f"transactions/{transfer['id']}",
            f"debts/{debt['id']}",
        ]
        for path in paths:
            self.assertEqual(self.post(f"{path}/delete/", version=1).status_code, 204)
        self.assertEqual(self.move_opening(self.old.pk, 5).status_code, 200)
        for path in paths:
            with self.subTest(path=path):
                refused = self.post(f"{path}/undo-delete/", version=2)
                self.assertEqual(refused.status_code, 400, refused.content)
                self.assertEqual(refused.json(), {"date": [TOO_OLD]})
        self.assertEqual(self.balance(self.old), Decimal("100"))
        # Moving the opening date back makes the same undo possible again.
        self.assertEqual(self.move_opening(self.old.pk, 40).status_code, 200)
        for path in paths:
            self.saved(f"{path}/undo-delete/", version=2)

    def record_due_date(self, plan: dict, due_on: str) -> Response:
        current = self.client.get(f"/api/v1/recurring/{plan['id']}/").json()
        return self.post(
            f"recurring/{plan['id']}/confirm/",
            version=current["version"],
            scheduled_date=due_on,
            timezone="UTC",
            transaction=self.entry_values(kind="expense", category=self.category.pk, amount="5.00"),
        )

    def test_opening_date_cannot_pass_a_waiting_recurring_payment(self) -> None:
        refusal = {
            "opening_date": [
                "A recurring payment from before this date is still waiting. "
                "Confirm or skip it first, or choose an earlier date."
            ]
        }
        plan = self.plan()  # Due 7 days ago and today.
        self.assertEqual(self.move_opening(self.old.pk, 6).json(), refusal)
        # Other accounts, and dates that leave every payment possible, are not affected.
        self.assertEqual(self.move_opening(self.main.pk, 6).status_code, 200)
        self.assertEqual(self.move_opening(self.old.pk, 7).status_code, 200)
        paused = self.saved(
            f"recurring/{plan['id']}/state/", version=1, state="paused", timezone="UTC"
        )
        self.assertEqual(self.move_opening(self.old.pk, 6).json(), refusal)
        self.saved(
            f"recurring/{plan['id']}/skip/",
            version=paused["version"],
            scheduled_date=self.day(7),
            timezone="UTC",
        )
        self.assertEqual(self.move_opening(self.old.pk, 6).status_code, 200)

    def test_payment_recorded_again_cannot_also_be_undeleted(self) -> None:
        plan, due_on = self.plan(), self.day(7)
        first = self.record_due_date(plan, due_on).json()["transaction"]
        self.assertEqual(self.post(f"transactions/{first}/delete/", version=1).status_code, 204)
        self.assertEqual(self.record_due_date(plan, due_on).status_code, 200)
        undone = self.post(f"transactions/{first}/undo-delete/", version=2)
        self.assertEqual(undone.status_code, 409)
        self.assertEqual(self.balance(self.old), Decimal("95"))
        self.assertEqual(MoneyTransaction.objects.filter(deleted_at=None).count(), 1)

    def test_payment_cannot_be_undeleted_after_its_date_was_skipped(self) -> None:
        plan, due_on = self.plan(), self.day(7)
        entry = self.record_due_date(plan, due_on).json()["transaction"]
        self.assertEqual(self.post(f"transactions/{entry}/delete/", version=1).status_code, 204)
        self.saved(
            f"recurring/{plan['id']}/skip/", version=2, scheduled_date=due_on, timezone="UTC"
        )
        self.assertEqual(
            self.post(f"transactions/{entry}/undo-delete/", version=2).status_code, 409
        )
        self.assertEqual(self.balance(self.old), Decimal("100"))

    def test_skipped_date_can_become_due_again(self) -> None:
        plan, due_on = self.plan(), self.day(7)
        skip = {"scheduled_date": due_on, "timezone": "UTC"}
        self.saved(f"recurring/{plan['id']}/skip/", version=1, **skip)
        path = f"recurring/{plan['id']}/undo-skip/"
        self.assertEqual(self.post(path, version=1, **skip).status_code, 409)
        restored = self.saved(path, version=2, **skip)
        self.assertEqual(restored["version"], 3)
        self.assertFalse(RecurringOutcome.objects.exists())
        pending = self.client.get(f"/api/v1/recurring/{plan['id']}/pending/?timezone=UTC").json()
        self.assertIn(due_on, pending["results"])
        # Only a skip can be undone here; recorded money is deleted from Activity.
        self.assertEqual(self.post(path, version=3, **skip).status_code, 409)
        self.assertEqual(self.record_due_date(plan, due_on).status_code, 200)
        self.assertEqual(self.post(path, version=4, **skip).status_code, 409)
        self.client.force_login(self.other)
        self.assertEqual(self.post(path, version=4, **skip).status_code, 404)

    def test_debt_of_an_archived_account_stays_settled(self) -> None:
        debt = self.debt()
        paid = self.repay(debt, account=self.main.pk, amount="40.00")
        self.saved(
            "transactions/",
            request_id="0f7a3b6e-0d1e-4a57-9d0e-2f4f4f0f6c11",
            **self.entry_values(kind="transfer", destination=self.main.pk, amount="60.00"),
        )
        self.saved(f"accounts/{self.old.pk}/archive/", archived=True)
        repayment = f"debts/{debt['id']}/repayments/{paid['id']}/"
        changed = self.repayment_values(account=self.main.pk, amount="30.00")
        for response in (
            self.post(f"{repayment}delete/", version=1),
            self.post(repayment, version=1, **changed),
        ):
            self.assertEqual(response.status_code, 400, response.content)
            self.assertEqual(response.json(), {"account": [LOCKED]})
        self.assertEqual(
            self.client.get(f"/api/v1/debts/{debt['id']}/").json()["remaining"], "0.00"
        )
        self.saved(f"accounts/{self.old.pk}/archive/", archived=False)
        self.saved(repayment, version=1, **changed)

    def test_old_open_debt_of_an_archived_account_can_still_be_repaid(self) -> None:
        debt = self.debt()
        self.archive_directly(self.old)
        self.repay(debt, account=self.main.pk, amount="40.00")


class NameTests(FinanceRulesTestCase):
    def account_named(self, name: str) -> Response:
        return self.post("accounts/", name=name, group=None, opening_iqd="0.00", opening_usd="0.00")

    def test_invisible_letters_do_not_make_a_new_name(self) -> None:
        for name in ("Main\u200b", "\u2060Main", "M\u00adain", "Main \u200f"):
            with self.subTest(name=name):
                response = self.account_named(name)
                self.assertEqual(response.status_code, 400)
                self.assertIn("already used", response.json()["name"][0])
        self.saved("account-groups/", name="Daily")
        self.assertEqual(self.post("account-groups/", name="Dai\u200bly").status_code, 400)
        self.assertEqual(self.post("expense-categories/", name_en="Fo\u200bod").status_code, 400)
        self.assertEqual(self.debt()["person"], self.debt(person_name="A\u200bli")["person"])

    def test_names_that_look_blank_are_refused(self) -> None:
        for name in ("\u200b", " \u2060 ", "\u3164\u200b", "\u2800"):
            with self.subTest(name=name):
                self.assertEqual(self.account_named(name).status_code, 400)
                self.assertEqual(self.post("account-groups/", name=name).status_code, 400)
                self.assertEqual(self.post("expense-categories/", name_en=name).status_code, 400)
                self.assertEqual(
                    self.post("recurring/", **self.plan_values(name=name)).status_code, 400
                )

    def test_ordinary_arabic_and_emoji_names_are_kept(self) -> None:
        for name in (
            "محفظة البيت",
            "💰",
            "👨\u200d👩\u200d👧 Home",
            "❤\ufe0f Savings",
            "50% off m²",
        ):
            with self.subTest(name=name):
                self.assertEqual(self.saved("account-groups/", name=name)["name"], name)


class PersonTests(FinanceRulesTestCase):
    def names(self) -> list[str]:
        people = self.client.get("/api/v1/debt-people/").json()["results"]
        return [person["name"] for person in people]

    def test_person_can_be_renamed(self) -> None:
        debt = self.debt(person_name="Alli")
        self.debt(person_name="Sara")
        path = f"debt-people/{debt['person']}/"
        self.assertEqual(self.saved(path, name="  Ali\u200b ")["name"], "Ali")
        self.assertEqual(self.saved(path, name="ALI")["name"], "ALI")
        taken = self.post(path, name="sara")
        self.assertEqual(taken.status_code, 400)
        self.assertEqual(taken.json(), {"name": ["Another person already has this name."]})
        self.assertEqual(self.post(path, name="").status_code, 400)
        self.assertEqual(self.names(), ["ALI", "Sara"])
        self.assertEqual(self.client.get(f"/api/v1/debts/{debt['id']}/").json()["version"], 1)
        self.client.force_login(self.other)
        self.assertEqual(self.post(path, name="Mine").status_code, 404)

    def delete_debt(self, debt: dict, version: int = 1) -> None:
        response = self.post(f"debts/{debt['id']}/delete/", version=version)
        self.assertEqual(response.status_code, 204)

    def delete_person(self, person_id: int) -> Response:
        return self.post(f"debt-people/{person_id}/delete/")

    def settled_debt(self, name: str) -> tuple[dict, dict]:
        debt = self.debt(person_name=name, amount="10.00")
        repayment = self.post(
            f"debts/{debt['id']}/repayments/",
            request_id=str(uuid4()),
            account=self.main.pk,
            amount="10.00",
            date=self.today.isoformat(),
            note="",
            timezone="UTC",
        )
        self.assertEqual(repayment.status_code, 201, repayment.content)
        return debt, repayment.json()

    def test_people_stay_when_their_debts_are_deleted(self) -> None:
        debt = self.debt(person_name="Ali")
        self.delete_debt(debt)
        self.assertEqual(self.names(), ["Ali"])

    def test_person_can_be_added_without_a_debt(self) -> None:
        added = self.post("debt-people/", name="  Ali\u200b ")
        self.assertEqual(added.status_code, 201, added.content)
        self.assertEqual(added.json()["name"], "Ali")
        self.assertEqual(self.names(), ["Ali"])
        taken = self.post("debt-people/", name="ALI")
        self.assertEqual(taken.status_code, 400)
        self.assertEqual(taken.json(), {"name": ["Another person already has this name."]})
        self.assertEqual(self.post("debt-people/", name="").status_code, 400)
        self.assertEqual(self.debt(person_name="Ali")["person"], added.json()["id"])

    def test_people_show_how_many_debts_they_have(self) -> None:
        self.post("debt-people/", name="Ali")
        self.settled_debt("Mona")
        self.settled_debt("Omar")
        self.debt(person_name="Omar")
        self.delete_debt(self.debt(person_name="Sara"))
        people = self.client.get("/api/v1/debt-people/").json()["results"]
        with self.assertNumQueries(1):
            self.assertEqual(len(DebtPersonSerializer(people_for(self.user), many=True).data), 4)
        self.assertEqual(
            [(row["name"], row["debt_count"], row["has_unsettled_debt"]) for row in people],
            [("Ali", 0, False), ("Mona", 1, False), ("Omar", 2, True), ("Sara", 0, False)],
        )
        one = self.client.get(f"/api/v1/debt-people/{people[2]['id']}/").json()
        self.assertEqual(one, people[2])

    def test_people_are_listed_by_name(self) -> None:
        for name in ("Sara", "Ali", "Mona"):
            self.post("debt-people/", name=name)
        self.assertEqual(self.names(), ["Ali", "Mona", "Sara"])
        # A small list can look sorted by luck, so check that an order is asked for.
        self.assertTrue(people_for(self.user).ordered)

    def test_unused_person_is_deleted_for_good(self) -> None:
        person = self.post("debt-people/", name="Ali").json()
        self.client.force_login(self.other)
        self.assertEqual(self.delete_person(person["id"]).status_code, 404)
        self.client.force_login(self.user)
        self.assertEqual(self.delete_person(person["id"]).status_code, 204)
        self.assertEqual(DebtPerson.objects.count(), 0)
        self.assertEqual(self.delete_person(person["id"]).status_code, 404)

    def test_person_with_an_unsettled_debt_cannot_be_deleted(self) -> None:
        self.settled_debt("Ali")
        unsettled = self.debt(person_name="Ali")
        refused = self.delete_person(unsettled["person"])
        self.assertEqual(refused.status_code, 400)
        self.assertEqual(
            refused.json(),
            {"person": ["This person has unsettled debts. Settle or delete them first."]},
        )
        self.assertEqual(self.names(), ["Ali"])

    def test_settled_debts_keep_the_name_of_a_deleted_person(self) -> None:
        debt, _ = self.settled_debt("Ali")
        self.assertEqual(self.delete_person(debt["person"]).status_code, 204)
        self.assertEqual(self.names(), [])
        kept = self.client.get(f"/api/v1/debts/{debt['id']}/").json()
        self.assertEqual((kept["person_name"], kept["remaining"]), ("Ali", "0.00"))
        self.assertEqual(self.post(f"debt-people/{debt['person']}/", name="Sara").status_code, 404)

    def test_adding_a_deleted_name_brings_the_person_back(self) -> None:
        debt, _ = self.settled_debt("Ali")
        self.assertEqual(self.delete_person(debt["person"]).status_code, 204)
        again = self.post("debt-people/", name="ALI")
        self.assertEqual((again.status_code, again.json()["id"]), (201, debt["person"]))
        self.assertEqual(self.names(), ["ALI"])

    def test_an_unsettled_debt_brings_a_deleted_person_back(self) -> None:
        with self.subTest("new debt with the same name"):
            debt, _ = self.settled_debt("Ali")
            self.assertEqual(self.delete_person(debt["person"]).status_code, 204)
            again = self.debt(person_name="ali", amount="10.00")
            self.assertEqual(again["person"], debt["person"])
            self.assertEqual(self.names(), ["Ali"])
        with self.subTest("deleted repayment"):
            debt, repayment = self.settled_debt("Mona")
            self.assertEqual(self.delete_person(debt["person"]).status_code, 204)
            path = f"debts/{debt['id']}/repayments/{repayment['id']}/delete/"
            self.assertEqual(self.post(path, version=1).status_code, 204)
            self.assertEqual(self.names(), ["Ali", "Mona"])
        with self.subTest("smaller repayment"):
            debt, repayment = self.settled_debt("Omar")
            self.assertEqual(self.delete_person(debt["person"]).status_code, 204)
            self.saved(
                f"debts/{debt['id']}/repayments/{repayment['id']}/",
                version=1,
                account=self.main.pk,
                amount="4.00",
                date=self.today.isoformat(),
                note="",
                timezone="UTC",
            )
            self.assertEqual(self.names(), ["Ali", "Mona", "Omar"])
        with self.subTest("undone debt deletion"):
            debt = self.debt(person_name="Sara", amount="10.00")
            self.delete_debt(debt)
            self.assertEqual(self.delete_person(debt["person"]).status_code, 204)
            self.assertEqual(self.names(), ["Ali", "Mona", "Omar"])
            self.saved(f"debts/{debt['id']}/undo-delete/", version=2)
            self.assertEqual(self.names(), ["Ali", "Mona", "Omar", "Sara"])

    def test_renaming_to_a_deleted_name_joins_them(self) -> None:
        deleted = self.debt(person_name="Ali")
        self.delete_debt(deleted)
        kept = self.debt(person_name="Alli")
        self.assertEqual(self.post(f"debt-people/{kept['person']}/", name="Ali").status_code, 400)
        self.assertEqual(self.delete_person(deleted["person"]).status_code, 204)
        self.saved(f"debt-people/{kept['person']}/", name="Ali")
        self.assertEqual(self.names(), ["Ali"])
        self.assertEqual(DebtPerson.objects.count(), 1)
        restored = self.saved(f"debts/{deleted['id']}/undo-delete/", version=2)
        self.assertEqual(restored["person"], kept["person"])


class DeviceTimezoneTests(FinanceRulesTestCase):
    def test_category_month_follows_the_device(self) -> None:
        # 22:00 on 31 January in UTC is already February in Baghdad.
        path = f"expense-categories/{self.category.pk}/archive/"
        self.saved(
            f"budgets/{self.category.pk}/",
            month="2026-01",
            version=0,
            scope="month",
            limit_iqd="5.00",
            limit_usd=None,
        )
        with patch(
            "app.finance.services.ledger.timezone.now",
            return_value=datetime(2026, 1, 31, 22, tzinfo=UTC),
        ):
            self.assertTrue(self.client.get(f"/api/v1/{path}").json()["has_budget"])
            local = self.client.get(f"/api/v1/{path}?timezone=Asia/Baghdad")
            self.assertFalse(local.json()["has_budget"])
            self.assertEqual(self.post(path, archived=True).status_code, 400)
            self.saved(path, archived=True, timezone="Asia/Baghdad")
        self.assertEqual(self.client.get(f"/api/v1/{path}?timezone=Nowhere").status_code, 400)
