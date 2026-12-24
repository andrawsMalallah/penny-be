from datetime import date
from decimal import Decimal
from unittest import skipUnless
from uuid import uuid4

from django.db import IntegrityError, connection, transaction
from django.test import TestCase
from rest_framework.response import Response
from rest_framework.test import APIClient

import app.finance.tests.test_transactions as ledger_tests
from app.finance.api.debt_serializers import DebtSerializer
from app.finance.models import Debt, DebtPerson, MoneyTransaction, OpeningBalance
from app.finance.services.accounts import accounts_for, save_account
from app.finance.services.debts import debts_for


class DebtTests(TestCase):
    post = ledger_tests.TransactionTests.post

    def setUp(self) -> None:
        ledger_tests.TransactionTests.setUp(self)
        self.root = "/api/v1/debts/"
        self.values = {
            "person": None,
            "person_name": "Mona",
            "direction": "owed_to_me",
            "origin": "existing",
            "account": None,
            "currency": "IQD",
            "amount": "100.00",
            "date": "2020-01-01",
            "note": "Original loan",
            "timezone": "Asia/Baghdad",
        }

    def debt(self, **overrides: object) -> Response:
        return self.post("", {**self.values, "request_id": str(uuid4()), **overrides})

    def pay(self, record: dict, **overrides: object) -> Response:
        return self.post(
            f"{record['id']}/repayments/",
            {
                "account": self.account.pk,
                "amount": "30.00",
                "date": "2026-01-02",
                "note": "Repayment",
                "timezone": "Asia/Baghdad",
                "request_id": str(uuid4()),
                **overrides,
            },
        )

    def detail(self, debt: dict) -> dict:
        return self.client.get(f"{self.root}{debt['id']}/").json()

    def update_debt(self, debt: dict, **overrides: object) -> Response:
        values = {
            field: debt[field]
            for field in (
                "person",
                "direction",
                "origin",
                "account",
                "currency",
                "amount",
                "date",
                "note",
                "version",
            )
        }
        return self.post(
            f"{debt['id']}/", {**values, "person_name": "", "timezone": "Asia/Baghdad", **overrides}
        )

    def update_payment(self, debt: dict, payment: dict, **overrides: object) -> Response:
        values = {
            field: payment[field] for field in ("account", "amount", "date", "note", "version")
        }
        return self.post(
            f"{debt['id']}/repayments/{payment['id']}/",
            {**values, "timezone": "Asia/Baghdad", **overrides},
        )

    def balance(self, currency: str = "iqd") -> Decimal:
        return getattr(accounts_for(self.user).get(pk=self.account.pk), f"balance_{currency}")

    def delete_payment(self, debt: dict, payment: dict) -> Response:
        return self.post(
            f"{debt['id']}/repayments/{payment['id']}/delete/", {"version": payment["version"]}
        )

    def test_existing_debts_original_dates_do_not_move_cash(self) -> None:
        for direction in ("owed_to_me", "i_owe"):
            response = self.debt(direction=direction)
            self.assertEqual(response.status_code, 201)
            self.assertEqual(response.json()["remaining"], "100.00")
            self.assertEqual(response.json()["repaid"], "0.00")
        self.assertEqual(self.balance(), Decimal("100"))
        self.assertEqual(MoneyTransaction.objects.count(), 0)
        self.assertEqual(DebtPerson.objects.count(), 1)

    def test_person_name_search_filters_debts(self) -> None:
        self.debt(person_name="Mona")
        self.debt(person_name="Nadia")
        self.assertEqual(
            self.client.get(self.root, {"person_search": "mon", "status": "all"}).json()["count"], 1
        )
        self.assertEqual(
            self.client.get(self.root, {"person_search": "missing"}).json()["count"], 0
        )
        self.assertEqual(self.client.get(self.root, {"person_search": "x" * 101}).status_code, 400)

    def test_new_lending_borrowing_and_activity_exclusions(self) -> None:
        lent = self.debt(origin="movement", account=self.account.pk, amount="60", date="2026-01-02")
        self.assertEqual(lent.status_code, 201)
        self.assertEqual(self.balance(), Decimal("40"))
        borrowed = self.debt(
            direction="i_owe",
            origin="movement",
            account=self.account.pk,
            amount="50",
            date="2026-01-02",
        )
        self.assertEqual(borrowed.status_code, 201)
        self.assertEqual(self.balance(), Decimal("90"))
        activity = self.client.get("/api/v1/transactions/").json()
        self.assertEqual(activity["count"], 2)
        self.assertEqual(activity["results"][0]["debt_person_name"], "Mona")
        self.assertEqual(activity["results"][0]["debt_role"], "principal")
        for kind in ("income", "expense"):
            self.assertEqual(
                self.client.get("/api/v1/transactions/", {"kind": kind}).json()["count"], 0
            )

    def test_partial_repayments_both_directions_update_remaining_and_cash(self) -> None:
        owed = self.debt().json()
        payment = self.pay(owed)
        self.assertEqual(payment.status_code, 201)
        self.assertEqual(payment.json()["kind"], "debt_in")
        self.assertEqual(self.detail(owed)["remaining"], "70.00")
        self.assertEqual(self.balance(), Decimal("130"))
        owing = self.debt(direction="i_owe").json()
        self.assertEqual(self.pay(owing, amount="40").status_code, 201)
        self.assertEqual(self.balance(), Decimal("90"))
        self.assertEqual(self.detail(owing)["remaining"], "60.00")

    def test_same_person_independent_currencies_and_case_insensitive_grouping(self) -> None:
        first = self.debt().json()
        second = self.debt(person_name="mONA", currency="USD").json()
        self.assertEqual(first["person"], second["person"])
        self.assertEqual(self.pay(second, amount="10").status_code, 201)
        self.assertEqual(self.detail(first)["remaining"], "100.00")
        self.assertEqual(self.balance("usd"), Decimal("30"))
        self.assertEqual(
            self.client.get(self.root, {"person": first["person"], "currency": "USD"}).json()[
                "count"
            ],
            1,
        )

    def test_settled_filter_and_overpayment_roll_back(self) -> None:
        debt = self.debt().json()
        self.assertEqual(self.pay(debt, amount="100.01").status_code, 400)
        self.assertEqual(self.balance(), Decimal("100"))
        self.assertEqual(self.pay(debt, amount="100").status_code, 201)
        self.assertEqual(self.client.get(self.root).json()["count"], 0)
        self.assertEqual(self.client.get(self.root, {"status": "settled"}).json()["count"], 1)
        self.assertEqual(self.pay(debt, amount="0.01").status_code, 400)

    def test_repayment_cannot_predate_debt_account_or_future(self) -> None:
        debt = self.debt(date="2026-01-03").json()
        for payment_date in ("2026-01-02", "2099-01-01", "2025-12-31"):
            self.assertEqual(self.pay(debt, date=payment_date).status_code, 400)
        self.assertEqual(self.pay(debt, date="2026-01-03").status_code, 201)
        self.assertEqual(self.debt(date="2099-01-01").status_code, 400)
        self.assertEqual(self.debt(origin="movement", account=self.account.pk).status_code, 400)

    def test_correction_respects_repayments_date_currency_direction_and_version(self) -> None:
        debt = self.debt().json()
        self.pay(debt)
        stale = self.update_debt(debt, amount="200")
        self.assertEqual(stale.status_code, 409)
        self.assertIn("debt", stale.json()["detail"])
        current = self.detail(debt)
        for values in (
            {"amount": "29.99"},
            {"currency": "USD"},
            {"direction": "i_owe"},
            {"date": "2026-01-03"},
        ):
            self.assertEqual(self.update_debt(current, **values).status_code, 400)
        response = self.update_debt(current, amount="40", note="Corrected")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["remaining"], "10.00")

    def test_delete_requires_removing_repayments_even_when_settled(self) -> None:
        debt = self.debt().json()
        payment = self.pay(debt, amount="100").json()
        self.assertEqual(self.post(f"{debt['id']}/delete/", {"version": 2}).status_code, 400)
        self.assertEqual(self.delete_payment(debt, payment).status_code, 204)
        current = self.detail(debt)
        self.assertEqual(current["remaining"], "100.00")
        self.assertEqual(
            self.post(f"{debt['id']}/delete/", {"version": current["version"]}).status_code, 204
        )
        self.assertEqual(self.client.get(f"{self.root}{debt['id']}/").status_code, 404)

    def test_borrowed_principal_spent_blocks_delete_and_reduction(self) -> None:
        debt = self.debt(
            direction="i_owe",
            origin="movement",
            account=self.account.pk,
            amount="100",
            date="2026-01-02",
        ).json()
        from app.finance.services.ledger import save_transaction

        save_transaction(
            self.user,
            {
                "account": self.account.pk,
                "category": self.category.pk,
                "kind": "expense",
                "currency": "IQD",
                "amount": Decimal("190"),
                "date": date(2026, 1, 3),
                "note": "",
                "timezone": "UTC",
                "request_id": uuid4(),
            },
        )
        self.assertEqual(self.post(f"{debt['id']}/delete/", {"version": 1}).status_code, 400)
        self.assertEqual(self.update_debt(debt, amount="80").status_code, 400)
        self.assertEqual(self.balance(), Decimal("10"))

    def test_received_repayment_spent_blocks_delete_and_reduction(self) -> None:
        debt = self.debt().json()
        payment = self.pay(debt, amount="100").json()
        from app.finance.services.ledger import save_transaction

        save_transaction(
            self.user,
            {
                "account": self.account.pk,
                "category": self.category.pk,
                "kind": "expense",
                "currency": "IQD",
                "amount": Decimal("190"),
                "date": date(2026, 1, 3),
                "note": "",
                "timezone": "UTC",
                "request_id": uuid4(),
            },
        )
        self.assertEqual(self.delete_payment(debt, payment).status_code, 400)
        self.assertEqual(self.update_payment(debt, payment, amount="80").status_code, 400)
        self.assertEqual(self.detail(debt)["remaining"], "0.00")

    def test_principal_and_repayment_outflows_never_overdraw(self) -> None:
        self.assertEqual(
            self.debt(
                origin="movement", account=self.account.pk, date="2026-01-02", amount="100.01"
            ).status_code,
            400,
        )
        debt = self.debt(direction="i_owe", amount="200").json()
        self.assertEqual(self.pay(debt, amount="100.01").status_code, 400)
        self.assertEqual(MoneyTransaction.objects.count(), 0)

    def test_repayment_edit_account_amount_and_delete_check_all_sides(self) -> None:
        target = save_account(
            self.user,
            {
                "name": "Savings",
                "group": None,
                "opening_iqd": Decimal("0"),
                "opening_usd": Decimal("0"),
            },
        )
        OpeningBalance.objects.filter(account=target).update(effective_date=date(2026, 1, 1))
        debt = self.debt().json()
        payment = self.pay(debt).json()
        changed = self.update_payment(debt, payment, account=target.pk, amount="40").json()
        self.assertEqual(self.balance(), Decimal("100"))
        self.assertEqual(accounts_for(self.user).get(pk=target.pk).balance_iqd, Decimal("40"))
        self.assertEqual(self.detail(debt)["remaining"], "60.00")
        self.assertEqual(self.delete_payment(debt, changed).status_code, 204)
        self.assertEqual(accounts_for(self.user).get(pk=target.pk).balance_iqd, 0)

    def test_origin_changes_update_cash_and_restore_one_principal(self) -> None:
        debt = self.debt(date="2026-01-02", amount="30").json()
        linked = self.update_debt(debt, origin="movement", account=self.account.pk).json()
        self.assertEqual(self.balance(), Decimal("70"))
        existing = self.update_debt(linked, origin="existing", account=None).json()
        self.assertEqual(self.balance(), Decimal("100"))
        self.assertEqual(
            self.update_debt(existing, origin="movement", account=self.account.pk).status_code, 200
        )
        self.assertEqual(MoneyTransaction.objects.filter(debt_id=debt["id"]).count(), 1)

    def test_person_corrections_and_foreign_references_are_private(self) -> None:
        foreign = save_account(
            self.other,
            {
                "name": "Foreign",
                "group": None,
                "opening_iqd": Decimal("0"),
                "opening_usd": Decimal("0"),
            },
        )
        person = DebtPerson.objects.create(user=self.other, name="Private")
        self.assertEqual(self.debt(person=person.pk, person_name="").status_code, 404)
        self.assertEqual(
            self.debt(origin="movement", account=foreign.pk, date="2026-01-02").status_code, 400
        )
        debt = self.debt().json()
        self.assertEqual(self.pay(debt, account=foreign.pk).status_code, 400)
        changed = self.update_debt(debt, person=None, person_name="Sam").json()
        self.assertEqual(changed["person_name"], "Sam")

    def test_debt_request_payload_retry_and_deleted_tombstone(self) -> None:
        request_id = str(uuid4())
        debt = self.debt(request_id=request_id).json()
        self.assertEqual(self.debt(request_id=request_id).status_code, 200)
        self.assertEqual(self.debt(request_id=request_id, amount="101").status_code, 409)
        self.assertEqual(self.post(f"{debt['id']}/delete/", {"version": 1}).status_code, 204)
        self.assertEqual(self.debt(request_id=request_id).status_code, 409)

    def test_repayment_retry_stale_version_and_tombstone(self) -> None:
        debt = self.debt().json()
        request_id = str(uuid4())
        payment = self.pay(debt, request_id=request_id).json()
        self.assertEqual(self.pay(debt, request_id=request_id).status_code, 200)
        self.assertEqual(self.pay(debt, request_id=request_id, amount="31").status_code, 409)
        edited = self.update_payment(debt, payment, note="Corrected").json()
        self.assertEqual(self.update_payment(debt, payment).status_code, 409)
        self.assertEqual(self.delete_payment(debt, payment).status_code, 409)
        self.assertEqual(self.delete_payment(debt, edited).status_code, 204)
        self.assertEqual(self.pay(debt, request_id=request_id).status_code, 409)

    def test_generic_activity_mutations_cannot_bypass_debt_integrity(self) -> None:
        debt = self.debt().json()
        payment = self.pay(debt).json()
        token = self.client.get("/api/v1/auth/csrf/").json()["csrf_token"]
        base = "/api/v1/transactions/"
        ordinary = {
            field: payment[field] for field in ("account", "amount", "date", "note", "version")
        }
        for suffix, values in [
            (f"{payment['id']}/delete/", {"version": 1}),
            (
                f"{payment['id']}/",
                {
                    **ordinary,
                    "kind": "income",
                    "currency": "IQD",
                    "category": None,
                    "timezone": "UTC",
                },
            ),
            (
                "",
                {
                    **ordinary,
                    "kind": "debt_in",
                    "currency": "IQD",
                    "timezone": "UTC",
                    "request_id": str(uuid4()),
                },
            ),
        ]:
            values.pop("version", None) if suffix == "" else None
            self.assertEqual(
                self.client.post(
                    base + suffix, values, format="json", HTTP_X_CSRFTOKEN=token
                ).status_code,
                400,
            )
        self.assertEqual(self.detail(debt)["remaining"], "70.00")

    def test_privacy_csrf_verified_user_and_read_no_side_effects(self) -> None:
        self.assertEqual(self.client.get(self.root).status_code, 200)
        self.assertEqual(DebtPerson.objects.count(), 0)
        debt = self.debt().json()
        payment = self.pay(debt).json()
        self.assertEqual(self.client.post(self.root, self.values, format="json").status_code, 403)
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(self.root).json()["count"], 0)
        self.assertEqual(self.client.get(f"{self.root}{debt['id']}/").status_code, 404)
        self.assertEqual(self.update_debt(debt).status_code, 404)
        self.assertEqual(self.pay(debt).status_code, 404)
        self.assertEqual(self.delete_payment(debt, payment).status_code, 404)
        self.client = APIClient()
        self.assertEqual(self.client.get(self.root).status_code, 403)
        self.user.email_verified = False
        self.user.save(update_fields=["email_verified"])
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(self.root).status_code, 403)

    def test_strict_input_and_fixed_repayment_currency(self) -> None:
        for values in (
            {"amount": "0"},
            {"amount": "-1"},
            {"amount": "1.001"},
            {"amount": 1},
            {"currency": "EUR"},
            {"person_name": ""},
            {"user": self.other.pk},
            {"origin": "existing", "account": self.account.pk},
            {"direction": "wrong"},
        ):
            self.assertEqual(self.debt(**values).status_code, 400)
        debt = self.debt().json()
        for values in ({"amount": "0"}, {"amount": 1}, {"currency": "USD"}, {"debt": 999}):
            self.assertEqual(self.pay(debt, **values).status_code, 400)

    @skipUnless(connection.vendor == "postgresql", "Full precision requires PostgreSQL")
    def test_exact_maximum_amount_and_incoming_overflow(self) -> None:
        debt = self.debt(amount="9999999999999999.99").json()
        self.assertEqual(debt["remaining"], "9999999999999999.99")
        OpeningBalance.objects.filter(account=self.account).update(
            iqd=Decimal("9999999999999999.99")
        )
        self.assertEqual(self.pay(debt, amount="0.01").status_code, 400)
        self.assertEqual(self.detail(debt)["repaid"], "0.00")

    def test_paginated_people_debts_payments_filters_and_query_bounds(self) -> None:
        for index in range(31):
            self.debt(person_name=f"Person {index}")
        self.assertEqual(len(self.client.get(self.root).json()["results"]), 10)
        self.assertEqual(len(self.client.get(self.root, {"page": 4}).json()["results"]), 1)
        people = self.client.get("/api/v1/debt-people/").json()
        self.assertEqual(len(people["results"]), 10)
        searched = self.client.get("/api/v1/debt-people/", {"search": "Person 2"}).json()
        self.assertEqual(searched["count"], 11)
        self.assertEqual(
            self.client.get("/api/v1/debt-people/", {"search": "x" * 101}).status_code, 400
        )
        self.assertNotIn("user", people["results"][0])
        debt = self.debt(amount="100").json()
        for _ in range(31):
            self.pay(debt, amount="1")
        self.assertEqual(
            len(self.client.get(f"{self.root}{debt['id']}/repayments/").json()["results"]), 10
        )
        with self.assertNumQueries(1):
            self.assertEqual(len(DebtSerializer(debts_for(self.user)[:30], many=True).data), 30)
        for query in ({"status": "wrong"}, {"person": -1}, {"currency": "EUR"}, {"user": 1}):
            self.assertEqual(self.client.get(self.root, query).status_code, 400)

    def test_database_constraints(self) -> None:
        debt = self.debt().json()
        for values in (
            {"amount": 0},
            {"direction": "bad"},
            {"currency": "EUR"},
            {"origin": "movement", "account": None},
        ):
            with self.assertRaises(IntegrityError), transaction.atomic():
                Debt.objects.filter(pk=debt["id"]).update(**values)
        payment = self.pay(debt).json()
        for values in ({"debt": None}, {"debt_role": ""}, {"kind": "income"}):
            with self.assertRaises(IntegrityError), transaction.atomic():
                MoneyTransaction.objects.filter(pk=payment["id"]).update(**values)

    def test_debt_request_uuid_does_not_collide_with_ordinary_money_request(self) -> None:
        from app.finance.services.ledger import save_transaction

        request_id = uuid4()
        save_transaction(
            self.user,
            {
                "account": self.account.pk,
                "category": None,
                "kind": "income",
                "currency": "IQD",
                "amount": Decimal("10"),
                "date": date(2026, 1, 2),
                "note": "",
                "timezone": "UTC",
                "request_id": request_id,
            },
        )
        response = self.debt(
            request_id=str(request_id),
            origin="movement",
            account=self.account.pk,
            date="2026-01-02",
            amount="10",
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(self.balance(), Decimal("100"))
        self.assertEqual(
            self.debt(
                request_id=str(request_id),
                origin="movement",
                account=self.account.pk,
                date="2026-01-02",
                amount="10",
            ).status_code,
            200,
        )

    def listed(self, **filters: object) -> list[int]:
        response = self.client.get(self.root, filters)
        self.assertEqual(response.status_code, 200, response.content)
        return [debt["id"] for debt in response.json()["results"]]

    def test_due_date_is_optional_and_can_be_changed(self) -> None:
        debt = self.debt().json()
        self.assertIsNone(debt["due_date"])
        changed = self.update_debt(debt, due_date="2026-03-01")
        self.assertEqual(changed.status_code, 200, changed.content)
        self.assertEqual(changed.json()["due_date"], "2026-03-01")
        removed = self.update_debt(changed.json(), due_date=None)
        self.assertIsNone(removed.json()["due_date"])

    def test_due_date_may_be_in_the_future_but_not_before_the_start(self) -> None:
        later = self.debt(due_date="2099-12-31")
        self.assertEqual(later.status_code, 201, later.content)
        same_day = self.debt(due_date=self.values["date"])
        self.assertEqual(same_day.status_code, 201, same_day.content)
        too_early = {"due_date": ["The due date cannot be before the start date."]}
        refused = self.debt(due_date="2019-12-31")
        self.assertEqual(refused.status_code, 400)
        self.assertEqual(refused.json(), too_early)
        self.assertEqual(self.debt(due_date="soon").status_code, 400)

    def test_retry_with_another_due_date_is_not_the_same_debt(self) -> None:
        request_id = str(uuid4())
        first = self.debt(request_id=request_id, due_date="2026-03-01")
        self.assertEqual(first.status_code, 201)
        again = self.debt(request_id=request_id, due_date="2026-03-01")
        self.assertEqual((again.status_code, again.json()["id"]), (200, first.json()["id"]))
        self.assertEqual(self.debt(request_id=request_id, due_date="2026-03-02").status_code, 409)

    def test_closest_due_date_comes_first(self) -> None:
        undated = self.debt(person_name="Aaron").json()["id"]
        late = self.debt(person_name="Bana", due_date="2026-06-01").json()["id"]
        near = self.debt(person_name="Ziad", due_date="2026-02-01").json()["id"]
        settled = self.debt(person_name="Omar", due_date="2026-01-15", amount="30.00").json()
        self.assertEqual(self.pay(settled, amount="30.00").status_code, 201)
        self.assertEqual(self.listed(), [near, late, undated])
        self.assertEqual(self.listed(status="all"), [near, late, undated, settled["id"]])

    def test_due_by_lists_only_open_debts_due_until_that_day(self) -> None:
        near = self.debt(person_name="Ziad", due_date="2026-02-01").json()["id"]
        self.debt(person_name="Bana", due_date="2026-02-02")
        self.debt(person_name="Aaron")
        settled = self.debt(person_name="Omar", due_date="2026-01-15", amount="30.00").json()
        self.assertEqual(self.pay(settled, amount="30.00").status_code, 201)
        self.assertEqual(self.listed(due_by="2026-02-01"), [near])
        self.assertEqual(self.client.get(self.root, {"due_by": "x"}).status_code, 400)

    def test_by_person_keeps_each_persons_debts_together(self) -> None:
        settled_only = self.debt(person_name="Omar", due_date="2026-01-15", amount="30.00").json()
        self.assertEqual(self.pay(settled_only, amount="30.00").status_code, 201)
        undated = self.debt(person_name="Aaron").json()["id"]
        later = self.debt(person_name="Bana", due_date="2026-03-01").json()["id"]
        ziad_undated = self.debt(person_name="Ziad").json()["id"]
        ziad_near = self.debt(person_name="Ziad", due_date="2026-02-01").json()["id"]
        ziad_settled = self.debt(person_name="Ziad", due_date="2026-01-10", amount="30.00").json()
        self.assertEqual(self.pay(ziad_settled, amount="30.00").status_code, 201)

        open_debts = [ziad_near, ziad_undated, later, undated]
        self.assertEqual(self.listed(by_person="true"), open_debts)
        self.assertEqual(
            self.listed(by_person="true", status="all"),
            [ziad_near, ziad_undated, ziad_settled["id"], later, undated, settled_only["id"]],
        )
        self.assertEqual(
            self.listed(by_person="true", status="settled"),
            [settled_only["id"], ziad_settled["id"]],
        )
        # Other lists keep the closest due date first, whoever it belongs to.
        self.assertEqual(self.listed(), [ziad_near, later, undated, ziad_undated])
