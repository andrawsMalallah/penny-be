import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("finance", "0008_debt_person"),
        ("identity", "0001_user"),
    ]

    operations = [
        migrations.CreateModel(
            name="Debt",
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
                    "person",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT, to="finance.debtperson"
                    ),
                ),
                (
                    "direction",
                    models.CharField(
                        choices=[("owed_to_me", "Owed to me"), ("i_owe", "I owe")], max_length=10
                    ),
                ),
                (
                    "origin",
                    models.CharField(
                        choices=[
                            ("existing", "Existing debt"),
                            ("movement", "New lending or borrowing"),
                        ],
                        max_length=8,
                    ),
                ),
                (
                    "account",
                    models.ForeignKey(
                        null=True, on_delete=django.db.models.deletion.PROTECT, to="finance.account"
                    ),
                ),
                (
                    "currency",
                    models.CharField(choices=[("IQD", "IQD"), ("USD", "USD")], max_length=3),
                ),
                ("amount", models.DecimalField(decimal_places=2, max_digits=18)),
                ("date", models.DateField()),
                ("due_date", models.DateField(null=True)),
                ("note", models.CharField(blank=True, max_length=500)),
                ("version", models.PositiveIntegerField(default=1)),
                ("request_id", models.UUIDField()),
                ("creation_payload", models.JSONField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("deleted_at", models.DateTimeField(null=True)),
            ],
            options={
                "ordering": ["person__name", "-date", "-id"],
                "indexes": [
                    models.Index(
                        fields=["user", "deleted_at", "person", "date"],
                        name="finance_deb_user_id_6a26b9_idx",
                    ),
                    models.Index(
                        fields=["user", "direction", "currency", "date"],
                        name="finance_deb_user_id_2ab33b_idx",
                    ),
                    models.Index(
                        fields=["user", "due_date"], name="finance_deb_user_id_37dc78_idx"
                    ),
                ],
                "constraints": [
                    models.UniqueConstraint(
                        fields=("user", "request_id"), name="unique_debt_request"
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("amount__gt", 0)), name="debt_positive_amount"
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("currency__in", ["IQD", "USD"])), name="debt_currency"
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("direction__in", ["owed_to_me", "i_owe"])),
                        name="debt_direction",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            models.Q(("account__isnull", True), ("origin", "existing")),
                            models.Q(("account__isnull", False), ("origin", "movement")),
                            _connector="OR",
                        ),
                        name="debt_origin_account",
                    ),
                ],
            },
        ),
    ]
