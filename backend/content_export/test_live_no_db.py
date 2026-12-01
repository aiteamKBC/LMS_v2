"""Authoritative reading boundaries without LMS bootstrap/database writes."""

import copy
import unittest
from unittest.mock import patch

from .contract import ExportError
from .live import allowed, catalogue_page, render_component
from .test_inventory_no_db import CONFIG


class LiveReadingTests(unittest.TestCase):
    def test_all_scope_is_an_explicit_runtime_switch(self):
        with patch.dict("os.environ", {"EVIDRISE_EXPORT_ALL_MODULES": "0"}):
            with self.assertRaises(ExportError):
                allowed(CONFIG, "another-module")
        with patch.dict("os.environ", {"EVIDRISE_EXPORT_ALL_MODULES": "1"}):
            allowed(CONFIG, "another-module")
            for invalid in ("../module", "x/y", "", "x" * 129):
                with self.assertRaises(ExportError):
                    allowed(CONFIG, invalid)

    def test_catalogue_reads_every_page_and_rejects_changed_source(self):
        rows = [{"id": f"m{i:03}", "title": f"Module {i}"} for i in range(236)]
        with patch("content_export.live.catalogue", return_value=rows):
            first = catalogue_page(CONFIG)
            second = catalogue_page(CONFIG, cursor=first["next_cursor"])
            last = catalogue_page(CONFIG, cursor=second["next_cursor"])
            self.assertEqual(len(first["items"] + second["items"] + last["items"]), 236)
            self.assertTrue(last["complete"])
            self.assertEqual(first["storage"], "source")
        with patch("content_export.live.catalogue", return_value=rows + [{"id": "new"}]):
            with self.assertRaises(ExportError) as error:
                catalogue_page(CONFIG, cursor=first["next_cursor"])
        self.assertEqual(error.exception.code, "snapshot_changed")

    def test_outline_excludes_bodies_answers_and_legacy_raw_payload(self):
        raw = {"id": "c1", "type": "reading", "description": "private body", "settings_json": {
            "readingContent": "full lesson", "legacySettings": {"answer": "private key"},
            "linkedQuizId": "12", "required": True, "legacySourceType": "mba-legacy",
        }}
        lite = render_component(copy.deepcopy(raw), outline=True)
        self.assertNotIn("description", lite)
        self.assertEqual(lite["settings"], {"linkedQuizId": "12", "required": True})
        self.assertEqual(lite["engine"], "native")
        full = render_component(copy.deepcopy(raw))
        self.assertEqual(full["settings"]["readingContent"], "full lesson")
        self.assertNotIn("legacySettings", full["settings"])
        self.assertTrue(full["has_body"])


if __name__ == "__main__":
    unittest.main()
