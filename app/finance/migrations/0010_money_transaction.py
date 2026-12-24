import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("finance", "0009_debt"),
        ("identity", "0001_user"),
    ]

    operations = [
        migrations.CreateModel(
            name="MoneyTransaction",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                (
                    "user",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE, to=settings.AUTH_USER_MODEL
                    ),
                ),
                (
                    "account",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="transactions",
                        to="finance.account",
                    ),
                ),
                (
                    "destination",
                    models.ForeignKey(
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="incoming_transfers",
                        to="finance.account",
                    ),
                ),
                (
                    "category",
                    models.ForeignKey(
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        to="finance.expensecategory",
                    ),
                ),
                (
                    "debt",
                    models.ForeignKey(
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="movements",
                        to="finance.debt",
                    ),
                ),
                ("debt_role", models.CharField(blank=True, default="", max_length=9)),
                (
                    "kind",
                    models.CharField(
                        choices=[
                            ("income", "Income"),
                            ("expense", "Expense"),
                            ("transfer", "Transfer"),
                            ("exchange", "Exchange"),
                            ("debt_in", "Debt money received"),
                            ("debt_out", "Debt money paid"),
                        ],
                        max_length=8,
                    ),
                ),
                (
                    "currency",
                    models.CharField(choices=[("IQD", "IQD"), ("USD", "USD")], max_length=3),
                ),
                ("amount", models.DecimalField(decimal_places=2, max_digits=18)),
                ("exchange_rate", models.DecimalField(decimal_places=6, max_digits=18, null=True)),
                (
                    "received_amount",
                    models.DecimalField(decimal_places=2, max_digits=18, null=True),
                ),
                ("date", models.DateField()),
                ("note", models.CharField(blank=True, max_length=500)),
                ("version", models.PositiveIntegerField(default=1)),
                ("request_id", models.UUIDField()),
                ("creation_payload", models.JSONField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("deleted_at", models.DateTimeField(null=True)),
            ],
            options={
                "ordering": ["-date", "-id"],
                "indexes": [
                    models.Index(
                        fields=["user", "deleted_at", "date", "id"],
                        name="finance_mon_user_id_6bd6fd_idx",
                    ),
                    models.Index(
                        fields=["account", "currency", "deleted_at", "date"],
                        name="finance_mon_account_dec6d1_idx",
                    ),
                    models.Index(
                        fields=["destination", "currency", "deleted_at", "date"],
                        name="finance_mon_destina_29ca28_idx",
                    ),
                    models.Index(
                        fields=["debt", "debt_role", "deleted_at", "date", "id"],
                        name="finance_mon_debt_id_121fa9_idx",
                    ),
                    models.Index(
                        fields=["user", "kind", "date"], name="finance_mon_user_id_ffc28d_idx"
                    ),
                    models.Index(
                        fields=["user", "currency", "date"], name="finance_mon_user_id_54540e_idx"
                    ),
                ],
                "constraints": [
                    models.UniqueConstraint(
                        fields=("user", "request_id"), name="unique_transaction_request"
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("amount__gt", 0)), name="transaction_positive_amount"
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("currency__in", ["IQD", "USD"])),
                        name="transaction_currency",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            (
                                "kind__in",
                                [
                                    "income",
                                    "expense",
                                    "transfer",
                                    "exchange",
                                    "debt_in",
                                    "debt_out",
                                ],
                            )
                        ),
                        name="transaction_kind",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            models.Q(
                                ("category__isnull", True),
                                (
                                    "kind__in",
                                    ["income", "transfer", "exchange", "debt_in", "debt_out"],
                                ),
                            ),
                            models.Q(("category__isnull", False), ("kind", "expense")),
                            _connector="OR",
                        ),
                        name="transaction_category_matches_kind",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            models.Q(
                                ("destination__isnull", False),
                                ("kind", "transfer"),
                                models.Q(("account", models.F("destination")), _negated=True),
                            ),
                            models.Q(
                                models.Q(("kind", "transfer"), _negated=True),
                                ("destination__isnull", True),
                            ),
                            _connector="OR",
                        ),
                        name="transaction_destination_matches_kind",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            models.Q(
                                ("exchange_rate__gt", 0),
                                ("exchange_rate__isnull", False),
                                ("kind", "exchange"),
                                ("received_amount__gt", 0),
                                ("received_amount__isnull", False),
                            ),
                            models.Q(
                                models.Q(("kind", "exchange"), _negated=True),
                                ("exchange_rate__isnull", True),
                                ("received_amount__isnull", True),
                            ),
                            _connector="OR",
                        ),
                        name="transaction_exchange_fields",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            models.Q(
                                ("debt__isnull", False),
                                ("debt_role__in", ["principal", "repayment"]),
                                ("kind__in", ["debt_in", "debt_out"]),
                            ),
                            models.Q(
                                models.Q(("kind__in", ["debt_in", "debt_out"]), _negated=True),
                                ("debt__isnull", True),
                                ("debt_role", ""),
                            ),
                            _connector="OR",
                        ),
                        name="transaction_debt_fields",
                    ),
                    models.UniqueConstraint(
                        condition=models.Q(("debt_role", "principal")),
                        fields=("debt",),
                        name="one_debt_principal_movement",
                    ),
                ],
            },
        ),
    ]
