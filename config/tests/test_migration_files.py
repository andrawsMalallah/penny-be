from django.apps import apps
from django.db.migrations import CreateModel
from django.db.migrations.loader import MigrationLoader
from django.test import SimpleTestCase


class MigrationFileTests(SimpleTestCase):
    def test_every_table_has_one_migration_file_of_its_own(self) -> None:
        files = MigrationLoader(None).disk_migrations
        for label in ("identity", "finance"):
            created_tables = []
            for (app_label, name), migration in files.items():
                if app_label != label:
                    continue
                with self.subTest(file=f"{label}.{name}"):
                    self.assertEqual([type(step) for step in migration.operations], [CreateModel])
                created_tables += [step.name for step in migration.operations]
            models = [model.__name__ for model in apps.get_app_config(label).get_models()]
            self.assertCountEqual(created_tables, models)
