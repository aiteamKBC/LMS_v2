"""Authoritative reading boundaries without LMS bootstrap/database writes."""

import copy
import unittest
from unittest.mock import patch

from .contract import ExportError
from .live import (
    allowed,
    catalogue_page,
    learner_assets,
    live_media,
    quiz_image_assets,
    render_component,
)
from .test_inventory_no_db import CONFIG


class LiveReadingTests(unittest.TestCase):
    def test_unchanged_catalogue_returns_a_revision_without_copying_metadata(self):
        with patch(
            "content_export.live.catalogue",
            return_value=[{"id": "m1", "title": "Source course"}],
        ):
            initial = catalogue_page(CONFIG)
            unchanged = catalogue_page(CONFIG, known_revision=initial["revision"])
        self.assertTrue(unchanged["unchanged"])
        self.assertEqual(unchanged["items"], [])
        self.assertEqual(unchanged["count"], 1)

    def test_inline_reading_images_are_source_scoped_assets(self):
        assets = learner_assets(
            {
                "readingContent": '<p>Read</p><img src="/curriculum_api/curriculum/uploads/diagram.png?sig=old">'
            },
            "reading",
        )
        self.assertEqual(len(assets), 1)
        self.assertEqual(assets[0]["kind"], "image")
        self.assertEqual(
            assets[0]["uri"], "/curriculum_api/curriculum/uploads/diagram.png"
        )

    def test_source_provider_identity_and_safe_embed_are_preserved(self):
        result = learner_assets(
            {
                "videoUrl": "https://drive.google.com/uc?id=source-file&token=remove",
                "embedCode": '<script>doNotRun()</script><iframe src="https://open.spotify.com/embed/episode/episode-id?secret=remove"></iframe>',
            },
            "video",
        )
        self.assertEqual({a["kind"] for a in result}, {"drive_embed", "spotify_embed"})
        self.assertIn(
            "https://drive.google.com/uc?id=source-file", {a["uri"] for a in result}
        )
        self.assertFalse(
            any(
                "token=" in a["uri"] or "secret=" in a["uri"] or "script" in a["uri"]
                for a in result
            )
        )
        link = learner_assets(
            {"readingUrl": "https://www.pmi.org/learning/source-article"}, "reading"
        )[0]
        self.assertEqual(link["kind"], "external_link")

    def test_quiz_image_grants_are_derived_from_the_actual_question_and_pair(self):
        quiz = {
            "questions": [
                {
                    "type": "image_matching",
                    "imageUrl": "https://files.blob.core.windows.net/q/main.png?sig=old",
                    "answers": [
                        {
                            "text": '{"imageUrl":"/curriculum_api/curriculum/uploads/pair.png","right":"A"}'
                        }
                    ],
                }
            ]
        }
        assets = quiz_image_assets(quiz)
        self.assertEqual(len(assets), 2)
        self.assertTrue(
            all(a["kind"] == "image" and "sig=" not in a["uri"] for a in assets)
        )
        with (
            patch(
                "content_export.live.activity",
                return_value={"payload": {"assets": assets}},
            ),
            patch("content_export.live.sign_asset") as signer,
        ):
            with self.assertRaises(ExportError):
                live_media(CONFIG, CONFIG.modules[0], "c1", "unrelated-image")
            signer.assert_not_called()
            signer.return_value = {
                "schema_version": "1",
                "source_id": CONFIG.source_id,
                "kind": "image",
            }
            result = live_media(CONFIG, CONFIG.modules[0], "c1", assets[0]["id"])
            self.assertEqual(result["schema_version"], "2")
            signer.assert_called_once_with(CONFIG, assets[0])

    def test_all_scope_is_an_explicit_runtime_switch(self):
        with (
            patch.dict("os.environ", {"EVIDRISE_EXPORT_ALL_MODULES": "0"}),
            self.assertRaises(ExportError),
        ):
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
        with (
            patch("content_export.live.catalogue", return_value=rows + [{"id": "new"}]),
            self.assertRaises(ExportError) as error,
        ):
            catalogue_page(CONFIG, cursor=first["next_cursor"])
        self.assertEqual(error.exception.code, "snapshot_changed")

    def test_outline_excludes_bodies_answers_and_legacy_raw_payload(self):
        raw = {
            "id": "c1",
            "type": "reading",
            "description": "private body",
            "settings_json": {
                "readingContent": "full lesson",
                "legacySettings": {"answer": "private key"},
                "linkedQuizId": "12",
                "required": True,
                "legacySourceType": "mba-legacy",
            },
        }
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
