import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("finance", "0010_money_transaction"),
        ("identity", "0001_user"),
    ]

    operations = [
        migrations.CreateModel(
            name="RecurringSchedule",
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
                ("name", models.CharField(max_length=100)),
                (
                    "kind",
                    models.CharField(
                        choices=[("income", "Income"), ("expense", "Expense")], max_length=7
                    ),
                ),
                (
                    "account",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT, to="finance.account"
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
                    "currency",
                    models.CharField(choices=[("IQD", "IQD"), ("USD", "USD")], max_length=3),
                ),
                ("amount", models.DecimalField(decimal_places=2, max_digits=18)),
                ("note", models.CharField(blank=True, max_length=500)),
                (
                    "frequency",
                    models.CharField(
                        choices=[
                            ("weekly", "Weekly"),
                            ("monthly", "Monthly"),
                            ("yearly", "Yearly"),
                        ],
                        max_length=7,
                    ),
                ),
                ("start_date", models.DateField()),
                ("end_date", models.DateField(null=True)),
                ("timing_boundary", models.DateField(null=True)),
                (
                    "state",
                    models.CharField(
                        choices=[
                            ("active", "Active"),
                            ("paused", "Paused"),
                            ("stopped", "Stopped"),
                        ],
                        default="active",
                        max_length=7,
                    ),
                ),
                ("version", models.PositiveIntegerField(default=1)),
                ("deleted_at", models.DateTimeField(default=None, null=True)),
                ("request_id", models.UUIDField()),
                ("creation_payload", models.JSONField()),
            ],
            options={
                "ordering": ["name", "id"],
                "indexes": [
                    models.Index(
                        fields=["user", "state", "name", "id"],
                        name="finance_rec_user_id_9858c2_idx",
                    )
                ],
                "constraints": [
                    models.UniqueConstraint(
                        fields=("user", "request_id"), name="unique_recurring_request"
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("amount__gt", 0)), name="recurring_positive_amount"
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("currency__in", ["IQD", "USD"])),
                        name="recurring_currency",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("frequency__in", ["weekly", "monthly", "yearly"])),
                        name="recurring_frequency",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("state__in", ["active", "paused", "stopped"])),
                        name="recurring_state",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            models.Q(("category__isnull", True), ("kind", "income")),
                            models.Q(("category__isnull", False), ("kind", "expense")),
                            _connector="OR",
                        ),
                        name="recurring_kind_category",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            ("end_date__isnull", True),
                            ("end_date__gte", models.F("start_date")),
                            _connector="OR",
                        ),
                        name="recurring_date_range",
                    ),
                ],
            },
        ),
    ]
