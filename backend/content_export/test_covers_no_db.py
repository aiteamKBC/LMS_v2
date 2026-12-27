import unittest
from contextlib import nullcontext
from unittest.mock import MagicMock, patch

from .contract import ExportError
from .covers import cover
from .test_inventory_no_db import CONFIG


class SourceCoverTests(unittest.TestCase):
    def test_cover_signs_only_the_image_attached_to_the_allowed_module(self):
        conn = MagicMock()
        conn.execute.return_value.fetchone.return_value = {
            "cover_image_url": "https://files.blob.core.windows.net/course-cover-images/course.webp?sig=expired"
        }
        with (
            patch("content_export.covers.source_connection", return_value=nullcontext(conn)),
            patch("content_export.live.module_row") as module,
            patch(
                "content_export.covers.sign_asset",
                return_value={"kind": "image", "url": "https://files.example.test/grant"},
            ) as sign,
        ):
            result = cover(CONFIG, "m1")
        module.assert_called_once_with(conn, "m1")
        self.assertEqual(result["module_id"], "m1")
        self.assertEqual(result["schema_version"], "2")
        self.assertNotIn("sig=", sign.call_args.args[1]["uri"])
        self.assertEqual(conn.execute.call_args.args[1], ["m1"])

    def test_other_scope_or_non_cover_container_cannot_get_a_cover_grant(self):
        with (
            patch("content_export.covers.source_connection") as connect,
            patch.dict("os.environ", {"EVIDRISE_EXPORT_ALL_MODULES": "0"}),
            self.assertRaises(ExportError),
        ):
            cover(CONFIG, "unrelated")
        connect.assert_not_called()
        conn = MagicMock()
        conn.execute.return_value.fetchone.return_value = {
            "cover_image_url": "https://files.blob.core.windows.net/private-evidence/private.png"
        }
        with (
            patch("content_export.covers.source_connection", return_value=nullcontext(conn)),
            patch("content_export.live.module_row"),
            patch("content_export.covers.sign_asset") as sign,
            self.assertRaises(ExportError),
        ):
            cover(CONFIG, "m1")
        sign.assert_not_called()
