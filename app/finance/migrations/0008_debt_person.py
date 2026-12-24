import django.db.models.deletion
import django.db.models.functions.text
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("finance", "0007_budget_rule"),
        ("identity", "0001_user"),
    ]

    operations = [
        migrations.CreateModel(
            name="DebtPerson",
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
                ("deleted_at", models.DateTimeField(null=True)),
            ],
            options={
                "ordering": ["name", "id"],
                "indexes": [
                    models.Index(
                        fields=["user", "name", "id"], name="finance_deb_user_id_6938c6_idx"
                    ),
                    models.Index(
                        fields=["user", "deleted_at", "name"], name="finance_deb_user_id_9aa866_idx"
                    ),
                ],
                "constraints": [
                    models.UniqueConstraint(
                        django.db.models.functions.text.Lower("name"),
                        models.F("user"),
                        name="unique_debt_person_name",
                    )
                ],
            },
        ),
    ]
