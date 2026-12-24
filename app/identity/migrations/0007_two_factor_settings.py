import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("identity", "0006_signed_in_session"),
    ]

    operations = [
        migrations.CreateModel(
            name="TwoFactorSettings",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                (
                    "user",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE, to=settings.AUTH_USER_MODEL
                    ),
                ),
                ("enabled", models.BooleanField(default=False)),
                ("secret_ciphertext", models.TextField(blank=True)),
                ("last_timecode", models.BigIntegerField(default=-1)),
                ("pending_ciphertext", models.TextField(blank=True)),
                ("pending_expires_at", models.DateTimeField(db_index=True, null=True)),
                ("pending_session_digest", models.CharField(blank=True, max_length=64)),
                ("recovery_hashes", models.JSONField(default=list)),
            ],
        ),
    ]
