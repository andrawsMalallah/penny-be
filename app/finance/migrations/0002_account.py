import django.db.models.deletion
import django.db.models.functions.text
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("finance", "0001_account_group"),
        ("identity", "0001_user"),
    ]

    operations = [
        migrations.CreateModel(
            name="Account",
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
                    "group",
                    models.ForeignKey(
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        to="finance.accountgroup",
                    ),
                ),
                ("name", models.CharField(max_length=100)),
                ("archived", models.BooleanField(default=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("target_iqd", models.DecimalField(decimal_places=2, max_digits=18, null=True)),
                ("target_usd", models.DecimalField(decimal_places=2, max_digits=18, null=True)),
                ("target_version", models.PositiveIntegerField(default=1)),
            ],
            options={
                "ordering": ["name", "id"],
                "indexes": [
                    models.Index(
                        fields=["user", "archived", "name", "id"],
                        name="finance_acc_user_id_cf6138_idx",
                    )
                ],
                "constraints": [
                    models.UniqueConstraint(
                        django.db.models.functions.text.Lower("name"),
                        models.F("user"),
                        name="unique_money_account_name",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            ("target_iqd__isnull", True), ("target_iqd__gt", 0), _connector="OR"
                        ),
                        name="account_target_iqd_positive",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            ("target_usd__isnull", True), ("target_usd__gt", 0), _connector="OR"
                        ),
                        name="account_target_usd_positive",
                    ),
                ],
            },
        ),
    ]
