import django.db.models.deletion
import django.db.models.functions.text
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("finance", "0004_category_setup"),
        ("identity", "0001_user"),
    ]

    operations = [
        migrations.CreateModel(
            name="ExpenseCategory",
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
                ("name_en", models.CharField(blank=True, max_length=100)),
                ("name_ar", models.CharField(blank=True, max_length=100)),
                ("icon", models.CharField(blank=True, default="", max_length=30)),
                ("archived", models.BooleanField(default=False)),
            ],
            options={
                "ordering": ["id"],
                "indexes": [
                    models.Index(
                        fields=["user", "archived", "id"], name="finance_exp_user_id_9ddfeb_idx"
                    )
                ],
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(("name_ar", ""), ("name_en", ""), _negated=True),
                        name="category_has_name",
                    ),
                    models.UniqueConstraint(
                        django.db.models.functions.text.Lower("name_en"),
                        models.F("user"),
                        condition=models.Q(("name_en", ""), _negated=True),
                        name="unique_category_english_name",
                    ),
                    models.UniqueConstraint(
                        django.db.models.functions.text.Lower("name_ar"),
                        models.F("user"),
                        condition=models.Q(("name_ar", ""), _negated=True),
                        name="unique_category_arabic_name",
                    ),
                ],
            },
        ),
    ]
