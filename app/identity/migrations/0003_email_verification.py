import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("identity", "0002_registration"),
    ]

    operations = [
        migrations.CreateModel(
            name="EmailVerification",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("email", models.EmailField(max_length=254, unique=True)),
                (
                    "registration",
                    models.ForeignKey(
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        to="identity.registration",
                    ),
                ),
                ("generation", models.UUIDField(default=uuid.uuid4)),
                ("code_hash", models.CharField(blank=True, max_length=128)),
                ("expires_at", models.DateTimeField(db_index=True, null=True)),
                ("failed_attempts", models.PositiveSmallIntegerField(default=0)),
            ],
        ),
    ]
