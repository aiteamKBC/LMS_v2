from contextlib import contextmanager
from unittest import TestCase
from unittest.mock import patch

from .selectors import inventory
from .test_inventory_no_db import CONFIG


class BootstrapDeletionTests(TestCase):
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
