import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("finance", "0012_recurring_window"),
    ]

    operations = [
        migrations.CreateModel(
            name="RecurringOutcome",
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
                        on_delete=django.db.models.deletion.CASCADE, to="finance.recurringschedule"
                    ),
                ),
                ("scheduled_date", models.DateField()),
                ("skipped", models.BooleanField(default=False)),
                (
                    "transaction",
                    models.OneToOneField(
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        to="finance.moneytransaction",
                    ),
                ),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=("schedule", "scheduled_date"), name="unique_recurring_slot"
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            models.Q(("skipped", True), ("transaction__isnull", True)),
                            models.Q(("skipped", False), ("transaction__isnull", False)),
                            _connector="OR",
                        ),
                        name="recurring_outcome_kind",
                    ),
                ],
            },
        ),
    ]
