import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("identity", "0005_password_reset"),
        ("sessions", "0001_initial"),
    ]

    operations = [
        migrations.CreateModel(
            name="SignedInSession",
            fields=[
                (
                    "session",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        primary_key=True,
                        serialize=False,
                        to="sessions.session",
                    ),
                ),
                (
                    "user",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE, to=settings.AUTH_USER_MODEL
                    ),
                ),
                ("generation", models.PositiveBigIntegerField()),
                ("browser", models.CharField(max_length=30)),
                ("device", models.CharField(max_length=30)),
                ("signed_in_at", models.DateTimeField(null=True)),
                ("last_active_at", models.DateTimeField()),
            ],
            options={
                "indexes": [
                    models.Index(
                        fields=["user", "-last_active_at", "session"], name="user_session_activity"
                    )
                ],
            },
        ),
    ]
