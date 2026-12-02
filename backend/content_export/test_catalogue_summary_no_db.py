"""Catalogue totals are aggregates inside a forced read-only boundary."""

import json
import sys
import unittest
from contextlib import nullcontext
from datetime import UTC, datetime
from types import ModuleType
from unittest.mock import MagicMock, patch

from django.db import DatabaseError

from . import catalogue_summary as summary
from .test_inventory_no_db import CONFIG  # noqa: F401 - hermetic settings


class CatalogueSummaryTests(unittest.TestCase):
    def test_recordings_dedupe_aliases_and_do_not_hide_missing_or_unready_sessions(
        self,
    ):
        def artifact(identity, occurrence, state="ready", hidden=False):
            return {
                "id": identity,
                "module_catalogue_id": "m1",
                "occurrence_id": occurrence,
                "scheduled_start": datetime(2026, 12, 1, tzinfo=UTC),
                "archive_status": "ready",
                "metadata": {
                    "callId": occurrence,
                    "createdDateTime": "start",
                    "endDateTime": "end",
                    "lmsBunnyRecording": {"state": state},
                    "lmsHiddenFromLearners": hidden,
                },
            }

        missing = artifact(None, "missing")
        conn = MagicMock()
        conn.execute.return_value = [
            artifact("a", "one", "pending"),
            artifact("alias", "one"),
            artifact("hidden", "two", hidden=True),
            missing,
        ]
        self.assertEqual(
            summary.recording_totals(conn, ["m1"]),
            {"m1": {"ready_recording_count": 1, "unready_recording_count": 2}},
        )
        self.assertTrue(conn.execute.call_args.args[0].lstrip().startswith("SELECT"))

    def test_enrichment_uses_source_rules_read_only_and_exports_no_learner_rows(self):
        activity = ModuleType("curriculum_api.catalogue_activity")
        activity.read_catalogue_facts = MagicMock(
            return_value={"m1": {"lastLiveDate": "2027-01-01"}}
        )
        counts = ModuleType("curriculum_api.learner_status_counts")
        counts.status_counts = MagicMock(
            return_value={
                "m1": {
                    "total": 36,
                    "statuses": {"active": 36},
                    "learners": [{"email": "never-export@example.test"}],
                }
            }
        )
        conn = MagicMock()
        rows = [
            {"id": "m1", "source_present": True},
            {"id": "legacy-course:1", "source_present": True},
        ]
        cursor = MagicMock()
        default = MagicMock()
        default.cursor.return_value.__enter__.return_value = cursor
        with (
            patch.dict(
                sys.modules, {activity.__name__: activity, counts.__name__: counts}
            ),
            patch.object(summary, "connection", default),
            patch.object(summary.transaction, "atomic", return_value=nullcontext()),
            patch.object(summary, "source_connection", return_value=nullcontext(conn)),
            patch.object(summary, "recording_totals", return_value={}) as recordings,
            patch.object(summary.cache, "get", return_value=None),
            patch.object(summary.cache, "set"),
        ):
            result = summary.enrich(rows)
        cursor.execute.assert_any_call("SET TRANSACTION READ ONLY")
        counts.status_counts.assert_called_once_with("module", ["m1"])
        recordings.assert_called_once_with(conn, ["m1"])
        self.assertEqual(result[0]["learner_count"], 36)
        self.assertEqual(result[0]["last_live_date"], "2027-01-01")
        self.assertNotIn("learners", json.dumps(result))
        self.assertNotIn("email", json.dumps(result))
        self.assertNotIn("learner_count", result[1])

    def test_cached_counts_never_open_another_source_transaction(self):
        with (
            patch.object(
                summary.cache, "get", return_value={"m1": {"learner_count": 0}}
            ),
            patch.object(summary, "source_connection") as connection,
        ):
            result = summary.enrich([{"id": "m1", "source_present": True}])
        self.assertEqual(result[0]["learner_count"], 0)
        connection.assert_not_called()

    def test_unavailable_counts_return_a_retryable_error_without_inventing_zero(self):
        activity = ModuleType("curriculum_api.catalogue_activity")
        activity.read_catalogue_facts = MagicMock(
            side_effect=DatabaseError("unavailable")
        )
        counts = ModuleType("curriculum_api.learner_status_counts")
        counts.status_counts = MagicMock()
        with (
            patch.dict(
                sys.modules, {activity.__name__: activity, counts.__name__: counts}
            ),
            patch.object(summary, "connection", MagicMock()),
            patch.object(summary.transaction, "atomic", return_value=nullcontext()),
            patch.object(summary.cache, "get", return_value=None),
        ):
            with self.assertRaises(summary.ExportError) as failure:
                summary.enrich([{"id": "m1", "source_present": True}])
        self.assertEqual(failure.exception.status, 503)
        counts.status_counts.assert_not_called()
