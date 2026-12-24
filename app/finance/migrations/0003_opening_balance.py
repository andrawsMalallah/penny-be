import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("finance", "0002_account"),
    ]

    operations = [
        migrations.CreateModel(
            name="OpeningBalance",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                (
                    "account",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="opening",
                        to="finance.account",
                    ),
                ),
                ("iqd", models.DecimalField(decimal_places=2, max_digits=18)),
                ("usd", models.DecimalField(decimal_places=2, max_digits=18)),
                ("recorded_at", models.DateTimeField(auto_now_add=True)),
                ("effective_date", models.DateField()),
            ],
            options={
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(("iqd__gte", 0)), name="opening_iqd_nonnegative"
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("usd__gte", 0)), name="opening_usd_nonnegative"
                    ),
                ],
            },
        ),
    ]
