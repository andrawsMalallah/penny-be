import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("identity", "0007_two_factor_settings"),
    ]

    operations = [
        migrations.CreateModel(
            name="TwoFactorLogin",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                (
                    "user",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE, to=settings.AUTH_USER_MODEL
                    ),
                ),
                ("password_auth_hash", models.CharField(max_length=64)),
                ("session_generation", models.PositiveBigIntegerField()),
                ("expires_at", models.DateTimeField(db_index=True)),
                ("failed_attempts", models.PositiveSmallIntegerField(default=0)),
                ("consumed", models.BooleanField(default=False)),
            ],
        ),
    ]
