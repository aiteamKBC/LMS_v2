"""Live delivery references retain source policy without source learner mutations."""

import copy
import unittest
from contextlib import contextmanager
from datetime import UTC, datetime
from unittest.mock import patch

from .contract import ExportError
from .meetings import artifact_state, delivery, join_reference, media, meeting_url
from .test_inventory_no_db import CONFIG, TOKEN


def fixture():
    return (
        {
            "id": "m1",
            "title": "Source delivery",
            "group_id": "g1",
            "cohort_id": "c1",
            "start_date": "2026-12-01",
            "end_date": "2027-01-01",
        },
        "m1",
        [
            {
                "id": "s1",
                "status": "scheduled",
                "timezone": "Europe/London",
                "join_url": "https://teams.microsoft.com/l/meeting?context=kept",
            }
        ],
        [
            {
                "id": "o1",
                "live_session_id": "s1",
                "session_number": 1,
                "status": "scheduled",
                "scheduled_start": datetime(2026, 12, 2, tzinfo=UTC),
                "scheduled_end": datetime(2026, 12, 2, 1, tzinfo=UTC),
                "join_url": "",
            }
        ],
        [],
        [
            {
                "id": "a1",
                "occurrence_id": "o1",
                "artifact_type": "recording",
                "metadata": {
                    "lmsBunnyRecording": {
                        "state": "ready",
                        "libraryId": "123",
                        "videoId": "12345678-1234-1234-1234-123456789012",
                    }
                },
                "created_datetime": None,
                "end_datetime": None,
                "scheduled_start": datetime(2026, 12, 2, tzinfo=UTC),
                "archive_status": "ready",
            }
        ],
    )


@contextmanager
def connection():
    yield object()


class MeetingReadingTests(unittest.TestCase):
    def test_delivery_and_recording_routes_pass_through_the_authenticated_http_entry(
        self,
    ):
        import json

        from django.test import RequestFactory
        from django.urls import resolve

        factory = RequestFactory()
        routes = (
            (
                "/modules/m1/delivery",
                {},
                "delivery",
                {"payload": {"module": {"id": "m1"}, "occurrences": []}},
            ),
            (
                "/modules/m1/recording",
                {"occurrence_id": "o1", "artifact_id": "a1"},
                "media",
                {"payload": {"url": "https://media.test/authorised"}},
            ),
        )
        for path, params, target, expected in routes:
            match = resolve(path, urlconf="content_export.live_urls")
            request = factory.get(path, params, HTTP_AUTHORIZATION="Bearer " + TOKEN)
            with (
                patch("content_export.live.ExportConfig.from_env", return_value=CONFIG),
                patch("content_export.live.cache.add", return_value=True),
                patch(
                    "content_export.meetings." + target, return_value=expected
                ) as operation,
            ):
                response = match.func(request, **match.kwargs)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(json.loads(response.content), expected)
            operation.assert_called_once()

    def test_teams_context_survives_but_foreign_or_credential_urls_are_rejected(self):
        self.assertEqual(
            meeting_url("https://teams.microsoft.com/l/meeting?context=required#drop"),
            "https://teams.microsoft.com/l/meeting?context=required",
        )
        for value in (
            "https://teams.microsoft.com.evil.test/join",
            "https://user:pass@teams.microsoft.com/join",
            "javascript:alert(1)",
            "https://teams.microsoft.com:444/join",
        ):
            self.assertEqual(meeting_url(value), "")

    def test_replaced_shared_group_link_wins_over_the_source_meeting_link(self):
        series = {"id": "s1", "join_url": "https://teams.microsoft.com/l/old"}
        occurrence = {
            "id": "o1",
            "session_number": 1,
            "join_url": "https://teams.microsoft.com/l/current",
        }
        authored = [
            {
                "module_catalogue_id": "owner",
                "occurrence_id": "o1",
                "link_override": "https://teams.microsoft.com/l/source-replacement",
            },
            {
                "module_catalogue_id": "duplicate",
                "link_override": "https://teams.microsoft.com/l/group-replacement",
            },
        ]
        self.assertEqual(
            join_reference("duplicate", "owner", series, occurrence, authored),
            "https://teams.microsoft.com/l/group-replacement",
        )
        self.assertEqual(
            join_reference("owner", "owner", series, occurrence, authored),
            "https://teams.microsoft.com/l/source-replacement",
        )

    def test_ready_legacy_archive_does_not_bypass_the_source_cutover_or_hidden_flag(
        self,
    ):
        row = {
            "metadata": {},
            "archive_status": "ready",
            "scheduled_start": datetime(2026, 11, 6, tzinfo=UTC),
        }
        self.assertEqual(artifact_state(row), "pending")
        row["scheduled_start"] = datetime(2026, 11, 1, tzinfo=UTC)
        self.assertEqual(artifact_state(row), "ready")
        row["metadata"] = {"lmsHiddenFromLearners": True}
        self.assertEqual(artifact_state(row), "hidden")
        row["metadata"] = ["invalid"]
        self.assertEqual(artifact_state(row), "ready")

    def test_delivery_exports_only_scoped_metadata_and_no_roster_or_storage_keys(self):
        with (
            patch("content_export.meetings.source_connection", connection),
            patch("content_export.meetings.load", return_value=fixture()),
        ):
            result = delivery(CONFIG, "m1")["payload"]
        occurrence = result["occurrences"][0]
        self.assertIn("context=kept", occurrence["join_url"])
        self.assertEqual(
            set(occurrence["recordings"][0]),
            {
                "id",
                "state",
                "created_at",
                "ended_at",
                "media_identity",
                "duration_seconds",
            },
        )
        self.assertEqual(result["module"]["group_id"], "g1")

    def test_source_hidden_recordings_and_cancelled_joins_are_not_exposed(self):
        value = fixture()
        value[2][0]["status"] = "cancelled"
        value[5][0]["metadata"]["lmsHiddenFromLearners"] = True
        with (
            patch("content_export.meetings.source_connection", connection),
            patch("content_export.meetings.load", return_value=value),
        ):
            result = delivery(CONFIG, "m1")["payload"]["occurrences"][0]
        self.assertEqual(result["join_url"], "")
        self.assertEqual(result["recordings"], [])

    def test_recording_grant_requires_the_same_occurrence_and_a_ready_visible_recording(
        self,
    ):
        with (
            patch("content_export.meetings.source_connection", connection),
            patch(
                "content_export.meetings.load",
                side_effect=lambda *args: copy.deepcopy(fixture()),
            ),
        ):
            with self.assertRaises(ExportError) as wrong:
                media(CONFIG, "m1", "another-occurrence", "a1")
            self.assertEqual(wrong.exception.status, 404)
            with (
                patch(
                    "curriculum_api.bunny_stream.library_secret",
                    return_value="synthetic-test-key-only",
                ),
                patch("content_export.meetings.time.time", return_value=100000),
            ):
                granted = media(CONFIG, "m1", "o1", "a1")["payload"]
        self.assertEqual(granted["kind"], "bunny_embed")
        self.assertIn("expires=100300", granted["url"])
        self.assertNotIn("synthetic-test-key-only", granted["url"])

    def test_processing_recording_never_falls_back_to_the_old_blob(self):
        value = fixture()
        value[5][0]["metadata"]["lmsBunnyRecording"]["state"] = "processing"
        with (
            patch("content_export.meetings.source_connection", connection),
            patch("content_export.meetings.load", return_value=value),
            self.assertRaises(ExportError) as pending,
        ):
            media(CONFIG, "m1", "o1", "a1")
        self.assertEqual(pending.exception.status, 409)
