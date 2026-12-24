import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("finance", "0006_budget_schedule"),
    ]

    operations = [
        migrations.CreateModel(
            name="BudgetRule",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                (
                    "schedule",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="rules",
                        to="finance.budgetschedule",
                    ),
                ),
                ("month", models.DateField()),
                ("recurring", models.BooleanField()),
                ("limit_iqd", models.DecimalField(decimal_places=2, max_digits=18, null=True)),
                ("limit_usd", models.DecimalField(decimal_places=2, max_digits=18, null=True)),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=("schedule", "month", "recurring"), name="unique_budget_rule"
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("month__day", 1)), name="budget_first_of_month"
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            ("limit_iqd__isnull", True), ("limit_iqd__gt", 0), _connector="OR"
                        ),
                        name="budget_iqd_positive",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            ("limit_usd__isnull", True), ("limit_usd__gt", 0), _connector="OR"
                        ),
                        name="budget_usd_positive",
                    ),
                ],
            },
        ),
    ]
