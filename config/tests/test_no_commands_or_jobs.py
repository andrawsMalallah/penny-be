"""The free host runs only the web process, so nothing may rely on a command or a job."""

from pathlib import Path

from django.conf import settings
from django.core.management import get_commands
from django.test import SimpleTestCase


class NoCommandsOrJobsTests(SimpleTestCase):
    def test_penny_adds_no_commands(self) -> None:
        penny_commands = [name for name, owner in get_commands().items() if owner.startswith("app")]
        self.assertEqual(penny_commands, [])

    def test_no_job_runner_is_installed(self) -> None:
        requirements = "".join(
            path.read_text(encoding="utf-8").lower()
            for path in Path(settings.BASE_DIR).glob("requirements*.txt")
        )
        self.assertIn("django", requirements)
        for runner in ("celery", "django-rq", "huey", "dramatiq", "apscheduler", "django-q"):
            with self.subTest(runner=runner):
                self.assertNotIn(runner, requirements)
