"""File identity and storage grants without database/network/bootstrap effects."""

import hashlib
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import httpx

from .test_inventory_no_db import CONFIG
from .content import assets_for, canonical_url, media_grant
from .contract import ExportError
from .file_references import legacy_reference, public_attachment, stored_attachment
from .file_recoveries import public_bytes, resolve


class FileReferenceTests(unittest.TestCase):
    def test_stable_attachment_survives_wrappers_without_provider_credentials(self):
        expected = "https://kentbusinesscollege.org/wp-json/kbc-lms/v1/material/12/view?attachment_id=34"
        for uri in (
            "https://kentbusinesscollege.org/wp-json/kbc-lms/v1/material/12/embed?attachment_id=34&token=private",
            "https://view.officeapps.live.com/op/embed.aspx?src=https%3A%2F%2Fkentbusinesscollege.org%2Fwp-json%2Fkbc-lms%2Fv1%2Fmaterial%2F12%2Fview%3Fattachment_id%3D34%26token%3Dprivate",
        ):
            self.assertEqual(canonical_url(uri), expected)
        for uri in (
            "https://kentbusinesscollege.org.evil.test/wp-json/kbc-lms/v1/material/12/view?attachment_id=34",
            "https://user:secret@kentbusinesscollege.org/wp-json/kbc-lms/v1/material/12/view?attachment_id=34",
            "https://kentbusinesscollege.org:9000/wp-json/kbc-lms/v1/material/12/view?attachment_id=34",
            "https://kentbusinesscollege.org/wp-json/kbc-lms/v1/material/12/view?attachment_id=34&attachment_id=35",
        ):
            self.assertIsNone(legacy_reference(uri))

    def test_attachment_change_has_a_different_asset_identity(self):
        uri = "https://kentbusinesscollege.org/wp-json/kbc-lms/v1/material/12/view?attachment_id="
        a = assets_for({"resourceUrl": uri + "34"}, "reading")
        b = assets_for({"resourceUrl": uri + "35"}, "reading")
        self.assertNotEqual(a[0]["id"], b[0]["id"])
        with (
            patch("content_export.content.component_assets", return_value=b),
            patch("content_export.file_references.stored_attachment") as storage,
            self.assertRaises(ExportError),
        ):
            media_grant(CONFIG, "m1", "c1", a[0]["id"])
        storage.assert_not_called()

    def test_selected_existing_file_gets_typed_read_only_grant(self):
        from curriculum_api import upload_storage
        from learner_api import evidence_storage

        container = Mock()
        for filename, kind in (
            ("slides.pptx", "powerpoint"),
            ("notes.docx", "document"),
            ("handout.pdf", "reading"),
            ("audio.mp3", "podcast"),
        ):
            container.list_blobs.return_value = [
                SimpleNamespace(name="_legacy_files/34/" + filename, size=512)
            ]
            with (
                patch.object(upload_storage, "azure_enabled", return_value=True),
                patch.object(
                    upload_storage, "container_name", return_value="curriculum-uploads"
                ),
                patch.object(evidence_storage, "_service_client") as client,
                patch.object(
                    evidence_storage,
                    "get_read_sas",
                    return_value="https://read-only.test/selected",
                ) as signer,
            ):
                client.return_value.get_container_client.return_value = container
                result = stored_attachment("34")
                self.assertEqual(result["kind"], kind)
                signer.assert_called_once_with(
                    "curriculum-uploads", "_legacy_files/34/" + filename, ttl_minutes=5
                )
                container.list_blobs.assert_called_with(
                    name_starts_with="_legacy_files/34/"
                )

    def test_missing_empty_or_ambiguous_storage_is_not_fabricated(self):
        from curriculum_api import upload_storage
        from learner_api import evidence_storage

        for items in (
            [],
            [SimpleNamespace(name="_legacy_files/34/empty.pdf", size=0)],
            [
                SimpleNamespace(name="_legacy_files/34/a.pdf", size=1),
                SimpleNamespace(name="_legacy_files/34/b.pdf", size=1),
            ],
        ):
            with (
                patch.object(upload_storage, "azure_enabled", return_value=True),
                patch.object(
                    upload_storage, "container_name", return_value="curriculum-uploads"
                ),
                patch.object(evidence_storage, "_service_client") as client,
                patch.object(evidence_storage, "get_read_sas") as signer,
                self.assertRaises(ExportError) as blocked,
            ):
                client.return_value.get_container_client.return_value.list_blobs.return_value = items
                stored_attachment("34")
            self.assertEqual(blocked.exception.code, "asset_unavailable")
            signer.assert_not_called()

    def test_original_public_attachment_is_typed_and_bound_to_the_exact_id(self):
        metadata = {
            "id": 34,
            "source_url": "https://kentbusinesscollege.org/wp-content/uploads/lesson.mp4",
            "mime_type": "video/mp4",
        }
        client = httpx.Client(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, json=metadata)
            )
        )
        with patch("content_export.file_references.httpx.Client", return_value=client):
            self.assertEqual(
                public_attachment("34"),
                {"url": metadata["source_url"], "kind": "video"},
            )
        for changes in (
            {"id": 35},
            {"source_url": "https://evil.test/wp-content/uploads/lesson.mp4"},
            {"source_url": "https://kentbusinesscollege.org/private/lesson.mp4"},
            {
                "source_url": "https://user:secret@kentbusinesscollege.org/wp-content/uploads/lesson.mp4"
            },
        ):
            client = httpx.Client(
                transport=httpx.MockTransport(
                    lambda request: httpx.Response(200, json={**metadata, **changes})
                )
            )
            with (
                patch(
                    "content_export.file_references.httpx.Client", return_value=client
                ),
                self.assertRaises(ExportError),
            ):
                public_attachment("34")

    def test_recovery_requires_both_exact_byte_hashes_and_the_complete_original_prefix(
        self,
    ):
        from django.core.cache import cache
        from curriculum_api import upload_storage
        from learner_api import evidence_storage

        cache.clear()
        source = b"%PDF-original-before-truncation"
        complete = source + b"-remaining-original-bytes\n%%EOF"
        record = {
            "bytes": len(source),
            "sha256": hashlib.sha256(source).hexdigest(),
            "replacement": "complete.pdf",
            "replacement_bytes": len(complete),
            "replacement_sha256": hashlib.sha256(complete).hexdigest(),
        }
        original, replacement, container = Mock(), Mock(), Mock()
        original.get_blob_properties.return_value = SimpleNamespace(
            size=len(source), etag="original-version"
        )
        replacement.get_blob_properties.return_value = SimpleNamespace(
            size=len(complete), etag="complete-version"
        )
        original.download_blob.return_value.readall.return_value = source
        replacement.download_blob.return_value.readall.return_value = complete
        container.get_blob_client.side_effect = lambda name: (
            original if name == "damaged.pdf" else replacement
        )
        with (
            patch("content_export.file_recoveries.RECOVERIES", {"damaged.pdf": record}),
            patch.object(
                upload_storage, "container_name", return_value="curriculum-uploads"
            ),
            patch.object(evidence_storage, "_service_client") as client,
        ):
            client.return_value.get_container_client.return_value = container
            self.assertEqual(resolve("damaged.pdf"), "complete.pdf")
            cache.clear()
            replacement.download_blob.return_value.readall.return_value = (
                b"wrong-content".ljust(len(complete), b".")
            )
            with self.assertRaises(ExportError):
                resolve("damaged.pdf")
            original.download_blob.return_value.readall.return_value = (
                b"a-new-author-edit".ljust(len(source), b".")
            )
            self.assertEqual(resolve("damaged.pdf"), "damaged.pdf")
        original.upload_blob.assert_not_called()
        replacement.upload_blob.assert_not_called()

    def test_public_original_requires_the_exact_complete_bytes_and_never_uploads(self):
        from django.core.cache import cache
        from curriculum_api import upload_storage
        from learner_api import evidence_storage

        cache.clear()
        source = b"%PDF-truncated"
        complete = source + b"-complete original\n%%EOF"
        uri = "https://kentbusinesscollege.org/wp-content/uploads/original.pdf"
        record = {
            "bytes": len(source),
            "sha256": hashlib.sha256(source).hexdigest(),
            "replacement": uri,
            "replacement_bytes": len(complete),
            "replacement_sha256": hashlib.sha256(complete).hexdigest(),
        }
        original, container = Mock(), Mock()
        original.get_blob_properties.return_value = SimpleNamespace(
            size=len(source), etag="version-public-probe"
        )
        original.download_blob.return_value.readall.return_value = source
        container.get_blob_client.return_value = original
        with (
            patch("content_export.file_recoveries.RECOVERIES", {"damaged.pdf": record}),
            patch.object(
                upload_storage, "container_name", return_value="curriculum-uploads"
            ),
            patch.object(evidence_storage, "_service_client") as service,
        ):
            service.return_value.get_container_client.return_value = container
            for body, valid in (
                (complete, True),
                (complete[:-1], False),
                (b"x" * len(complete), False),
                (complete + b"excess", False),
            ):
                cache.clear()
                client = httpx.Client(
                    transport=httpx.MockTransport(
                        lambda request: httpx.Response(200, content=body)
                    )
                )
                with patch(
                    "content_export.file_recoveries.httpx.Client", return_value=client
                ):
                    if valid:
                        self.assertEqual(resolve("damaged.pdf"), uri)
                    else:
                        with self.assertRaises(ExportError):
                            resolve("damaged.pdf")
            original.download_blob.return_value.readall.return_value = b"author update!"
            with patch("content_export.file_recoveries.public_bytes") as public:
                self.assertEqual(resolve("damaged.pdf"), "damaged.pdf")
                public.assert_not_called()
        original.upload_blob.assert_not_called()

    def test_public_recovery_never_follows_an_untrusted_manifest_location(self):
        for uri in (
            "http://kentbusinesscollege.org/wp-content/uploads/x.pdf",
            "https://evil.test/wp-content/uploads/x.pdf",
            "https://kentbusinesscollege.org/private/x.pdf",
            "https://user:secret@kentbusinesscollege.org/wp-content/uploads/x.pdf",
        ):
            with (
                patch("content_export.file_recoveries.httpx.Client") as client,
                self.assertRaises(ExportError),
            ):
                public_bytes({"replacement": uri, "replacement_bytes": 100})
            client.assert_not_called()

    def test_public_recovery_is_not_misinterpreted_as_a_storage_blob_name(self):
        from curriculum_api import upload_storage
        from learner_api import evidence_storage
        from .content import sign_asset

        uri = "https://kentbusinesscollege.org/wp-content/uploads/original.pdf"
        with (
            patch.object(upload_storage, "azure_enabled", return_value=True),
            patch("content_export.file_recoveries.resolve", return_value=uri),
            patch.object(evidence_storage, "get_read_sas") as signer,
        ):
            grant = sign_asset(
                CONFIG,
                {
                    "uri": "/curriculum_api/curriculum/uploads/original.pdf",
                    "kind": "reading",
                },
            )
        self.assertEqual(grant["url"], uri)
        signer.assert_not_called()
