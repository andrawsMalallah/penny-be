import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("finance", "0005_expense_category"),
    ]

    operations = [
        migrations.CreateModel(
            name="BudgetSchedule",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                (
                    "category",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE, to="finance.expensecategory"
                    ),
                ),
                ("version", models.PositiveIntegerField(default=0)),
            ],
        ),
    ]
