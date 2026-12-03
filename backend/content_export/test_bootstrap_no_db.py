from contextlib import contextmanager
from unittest import TestCase
from unittest.mock import MagicMock, patch

import psycopg
from django.test import override_settings
from psycopg.pq import Format
from psycopg.types.string import TextLoader

from .selectors import inventory, source_connection
from .test_inventory_no_db import CONFIG


class BootstrapDeletionTests(TestCase):
    def test_standalone_json_loader_isolated_from_django_global_text_loaders(self):
        original_json = psycopg.adapters.get_loader(114, Format.TEXT)
        original_jsonb = psycopg.adapters.get_loader(3802, Format.TEXT)
        try:
            psycopg.adapters.register_loader("json", TextLoader)
            psycopg.adapters.register_loader("jsonb", TextLoader)
            with (
                override_settings(
                    DATABASES={
                        "default": {
                            "ENGINE": "django.db.backends.postgresql",
                            "HOST": "source.test",
                            "NAME": "test",
                            "USER": "test",
                            "PASSWORD": "synthetic",
                        }
                    }
                ),
                patch(
                    "content_export.selectors.psycopg.connect", return_value=MagicMock()
                ) as connect,
                source_connection(),
            ):
                pass
            context = connect.call_args.kwargs["context"]
            for oid in (114, 3802):
                loader = context.get_loader(oid, Format.TEXT)(oid)
                self.assertEqual(
                    loader.load(b'{"linkedQuizId":"4"}'), {"linkedQuizId": "4"}
                )
                global_loader = psycopg.adapters.get_loader(oid, Format.TEXT)(oid)
                self.assertEqual(
                    global_loader.load(b'{"linkedQuizId":"4"}'), '{"linkedQuizId":"4"}'
                )
            self.assertIn(
                "default_transaction_read_only=on", connect.call_args.kwargs["options"]
            )
        finally:
            psycopg.adapters.register_loader("json", original_json)
            psycopg.adapters.register_loader("jsonb", original_jsonb)

    def source(self, modules):
        @contextmanager
        def connection():
            class Reader:
                def execute(self, query, args):
                    return modules if "FROM curriculum.modules WHERE" in query else []

            yield Reader()

        return connection

    def test_hard_deleted_allowed_material_has_explicit_tombstone_after_cursor_expiry(
        self,
    ):
        with patch("content_export.selectors.source_connection", self.source([])):
            result = inventory(CONFIG)
        self.assertEqual([row["external_id"] for row in result], list(CONFIG.modules))
        self.assertTrue(
            all(row["op"] == "delete" and row["payload"] is None for row in result)
        )

    def test_grader_change_invalidates_inventory_without_a_quiz_row_write(self):
        row = {
            "module_catalogue_id": "m1",
            "programme_id": "p1",
            "cohort_id": "co1",
            "group_id": "g1",
            "title": "Material",
            "start_date": None,
            "end_date": None,
            "schedule_mode": "weekly",
            "deleted_at": None,
            "is_programme_deleted": False,
        }
        with patch("content_export.selectors.source_connection", self.source([row])):
            with patch(
                "content_export.content.native_engine", return_value="engine-v1"
            ):
                first = inventory(CONFIG)[0]["revision"]
            with patch(
                "content_export.content.native_engine", return_value="engine-v2"
            ):
                second = inventory(CONFIG)[0]["revision"]
        self.assertNotEqual(first, second)
