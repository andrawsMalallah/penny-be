import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("finance", "0011_recurring_schedule"),
    ]

    operations = [
        migrations.CreateModel(
            name="RecurringWindow",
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
                        related_name="windows",
                        to="finance.recurringschedule",
                    ),
                ),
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
                ("anchor", models.DateField()),
                ("begins", models.DateField()),
                ("ends", models.DateField(null=True)),
            ],
            options={
                "ordering": ["begins", "id"],
                "indexes": [
                    models.Index(
                        fields=["schedule", "begins", "ends"], name="finance_rec_schedul_80b005_idx"
                    )
                ],
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(
                            ("ends__isnull", True),
                            ("ends__gte", models.F("begins")),
                            _connector="OR",
                        ),
                        name="recurring_window_range",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("frequency__in", ["weekly", "monthly", "yearly"])),
                        name="recurring_window_frequency",
                    ),
                ],
            },
        ),
    ]
