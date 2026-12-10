"""Read-only content contract and scoped media regressions, without a database."""

import unittest
from unittest.mock import patch

from .content import (
    assets_for,
    canonical_url,
    content_page,
    load_content,
    media_grant,
    native_engine,
)
from .contract import ExportError
from .test_inventory_no_db import CONFIG


def bundle():
    return {
        "module": {"id": "m1", "title": "First material"},
        "weeks": [{"id": "w1"}],
        "components": [
            {
                "id": "c1",
                "type": "video",
                "assets": [
                    {
                        "id": "a1",
                        "kind": "video",
                        "uri": "https://www.youtube.com/watch?v=test",
                    }
                ],
            }
        ],
        "quizzes": [],
        "sessions": [],
        "occurrences": [],
    }


class ContentExportTests(unittest.TestCase):
    def test_scope_is_checked_before_a_source_connection_is_opened(self):
        with (
            patch("content_export.content.source_connection") as connection,
            self.assertRaises(ExportError) as error,
        ):
            load_content(CONFIG, "other-material")
        connection.assert_not_called()
        self.assertEqual(error.exception.status, 403)

    def test_signed_credentials_are_not_copied_into_content_snapshots(self):
        self.assertEqual(
            canonical_url(
                "https://files.example.test/file.pdf?sig=private&token=private"
            ),
            "https://files.example.test/file.pdf",
        )
        self.assertEqual(
            canonical_url("https://www.youtube.com/watch?v=video-id&token=private"),
            "https://www.youtube.com/watch?v=video-id",
        )
        self.assertEqual(canonical_url("http://example.test/file"), "")
        self.assertEqual(canonical_url("https://user:secret@example.test/file"), "")
        assets = assets_for(
            {
                "uploadedFileUrl": "https://files.example.test/file.pdf?sig=private",
                "teamsAttendees": [{"email": "private@example.test"}],
            },
            "reading",
        )
        self.assertEqual(len(assets), 1)
        self.assertNotIn("private", str(assets))

    def test_paged_content_is_complete_and_revision_bound(self):
        data = bundle()
        with patch("content_export.content.load_content", return_value=data):
            page = content_page(CONFIG, "m1", 1)
            identity = page["snapshot_id"]
            received = []
            while True:
                received += page["items"]
                self.assertEqual(page["snapshot_id"], identity)
                if page["complete"]:
                    break
                page = content_page(CONFIG, "m1", 1, page["next_cursor"])
        self.assertEqual(len(received), 3)
        self.assertEqual(page["record_count"], 3)

    def test_media_identity_is_bound_to_the_resource_not_just_the_field(self):
        original = assets_for(
            {"videoUrl": "https://www.youtube.com/watch?v=original"}, "video"
        )
        updated = assets_for(
            {"videoUrl": "https://www.youtube.com/watch?v=replacement"}, "video"
        )
        self.assertNotEqual(original[0]["id"], updated[0]["id"])
        with (
            patch("content_export.content.component_assets", return_value=updated),
            self.assertRaises(ExportError) as error,
        ):
            media_grant(CONFIG, "m1", "c1", original[0]["id"])
        self.assertEqual(error.exception.status, 404)

    def test_duplicate_resource_aliases_are_not_rendered_repeatedly(self):
        assets = assets_for(
            {
                "videoUrl": "https://youtu.be/lesson",
                "source_url": "https://youtu.be/lesson",
                "uploadedFileUrl": "/curriculum_api/curriculum/uploads/slides.pdf",
            },
            "video",
        )
        self.assertEqual(len(assets), 2)
        self.assertEqual([asset["kind"] for asset in assets], ["video", "reading"])

    def test_only_public_college_uploads_are_allowed_without_a_signer(self):
        for path, allowed in [
            ("/wp-content/uploads/lesson.pdf", True),
            ("/private/lesson.pdf", False),
        ]:
            assets = [
                {
                    "id": "a1",
                    "kind": "reading",
                    "uri": "https://kentbusinesscollege.org" + path,
                }
            ]
            with patch("content_export.content.component_assets", return_value=assets):
                if allowed:
                    self.assertEqual(
                        media_grant(CONFIG, "m1", "c1", "a1")["kind"], "reading"
                    )
                else:
                    with self.assertRaises(ExportError):
                        media_grant(CONFIG, "m1", "c1", "a1")

    def test_edit_between_pages_never_yields_a_mixed_snapshot(self):
        with patch("content_export.content.load_content", return_value=bundle()):
            page = content_page(CONFIG, "m1", 1)
        changed = bundle()
        changed["module"]["title"] = "Changed"
        with (
            patch("content_export.content.load_content", return_value=changed),
            self.assertRaises(ExportError) as error,
        ):
            content_page(CONFIG, "m1", 1, page["next_cursor"])
        self.assertEqual(error.exception.status, 409)

    def test_content_cursor_is_bound_to_material(self):
        with patch("content_export.content.load_content", return_value=bundle()):
            page = content_page(CONFIG, "m1", 1)
        with self.assertRaises(ExportError):
            content_page(CONFIG, "m2", 1, page["next_cursor"])

    def test_large_single_entity_fails_explicitly(self):
        data = bundle()
        data["module"]["description"] = "x" * (1024 * 1024 + 1)
        with (
            patch("content_export.content.load_content", return_value=data),
            self.assertRaises(ExportError) as error,
        ):
            content_page(CONFIG, "m1")
        self.assertEqual(error.exception.status, 413)

    def test_media_is_resolved_only_from_the_selected_component(self):
        with patch(
            "content_export.content.component_assets",
            return_value=bundle()["components"][0]["assets"],
        ):
            result = media_grant(CONFIG, "m1", "c1", "a1")
            self.assertEqual(result["url"], "https://www.youtube.com/watch?v=test")
            for component, asset in [("c1", "other")]:
                with self.assertRaises(ExportError):
                    media_grant(CONFIG, "m1", component, asset)

    def test_unknown_private_provider_is_not_returned_as_a_public_link(self):
        data = bundle()
        data["components"][0]["assets"][0]["uri"] = "https://unapproved.test/private"
        with (
            patch(
                "content_export.content.component_assets",
                return_value=data["components"][0]["assets"],
            ),
            self.assertRaises(ExportError) as error,
        ):
            media_grant(CONFIG, "m1", "c1", "a1")
        self.assertEqual(error.exception.code, "unsupported_media_provider")

    def test_native_grading_version_is_derived_from_source_functions(self):
        engine = native_engine()
        self.assertTrue(engine.startswith("apprentice-native-v1:"))
        self.assertEqual(len(engine.split(":")[1]), 64)


if __name__ == "__main__":
    unittest.main()
