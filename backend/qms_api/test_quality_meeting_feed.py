"""Regression tests for meeting metadata. No database or network connection."""
from datetime import date, datetime, timedelta, timezone
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, call, patch

from django.test import RequestFactory
from django.urls import resolve
import psycopg

from qms_api.quality_stream import meeting_feed as feed


class MeetingFeedTests(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.path = "/hub/meetings/feed/"
        self.handle = MagicMock(vendor="postgresql", in_atomic_block=False)
        self.handle.get_autocommit.return_value = True
        self.db = self.handle.connection
        self.results = self.db.execute.return_value.fetchall
        self.results.return_value = []
        self.enterContext(patch.object(feed, "connections", {"default": self.handle}))
        self.account = self.enterContext(patch(
            "login.permissions.authenticate_request", return_value=SimpleNamespace(role="admin")
        ))
        self.enterContext(patch("login.permissions.session_unreadable", return_value=False))
        self.grant = self.enterContext(patch(
            "login.permissions._accesses_of", return_value=frozenset({"super-admin"})
        ))
        self.start = datetime(2025, 4, 1, 9, 30, tzinfo=timezone.utc)
        self.row = ("coaching", "private-ref", self.start, self.start + timedelta(hours=1),
                    "Coach   Example", "mcr", True, False, True, 2)

    def read(self, suffix="", *, status=200):
        response = feed.meetings(self.factory.get(self.path + suffix))
        self.assertEqual(response.status_code, status)
        self.assertIn("no-store", response["Cache-Control"])
        return json.loads(response.content)

    def test_url_does_not_fall_through_to_generic_hub_view(self):
        self.assertIs(resolve(self.path, urlconf="qms_api.urls").func, feed.meetings)

    def test_read_only_method(self):
        for verb in ("POST", "DELETE", "PUT", "PATCH", "HEAD"):
            with self.subTest(verb=verb):
                response = feed.meetings(self.factory.generic(verb, self.path))
                self.assertEqual(response.status_code, 405)
        self.account.assert_not_called()
        self.handle.ensure_connection.assert_not_called()

    def test_protected_before_reading(self):
        self.account.return_value = None
        self.read(status=401)
        for role in ("learner", "employer"):
            self.account.return_value = SimpleNamespace(role=role)
            self.read(status=403)
        self.account.return_value = SimpleNamespace(role="staff")
        self.grant.return_value = frozenset({"coach"})
        self.read(status=403)
        self.handle.ensure_connection.assert_not_called()

    def test_invalid_parameters_do_not_query(self):
        for query in ("?from=2023-02-29", "?from=2026-01-02&to=2026-01-01",
                      "?to=2026-01-01&to=2026-01-01", "?from=2026-1-8",
                      "?to=2101-01-01", "?owner=private", "?library=822010"):
            with self.subTest(query=query):
                self.assertEqual(self.read(query, status=400), {"error": "invalid_period"})
        self.handle.ensure_connection.assert_not_called()

    def test_bound_dates_read_only_transaction_and_empty_result(self):
        data = self.read("?from=2024-02-29&to=2024-03-01")
        self.assertEqual(data["rows"], [])
        self.assertIsNotNone(datetime.fromisoformat(data["asOf"]).tzinfo)
        self.db.transaction.assert_called_once_with()
        statements = self.db.execute.call_args_list
        self.assertEqual(statements[0], call("SET TRANSACTION READ ONLY"))
        self.assertEqual(statements[-1].args[1],
                         (date(2024, 2, 29),) * 2 + (date(2024, 3, 1),) * 2 + (feed.MAX_ROWS + 1,))
        self.assertNotIn("2024-02-29", statements[-1].args[0])

    def test_identifiers_are_opaque_stable_and_source_scoped(self):
        self.results.return_value = [self.row, ("live", *self.row[1:5], "7", True, True, False, 1)]
        data = self.read()
        coach, lecture = data["rows"]
        self.assertEqual(data["rows"], self.read()["rows"])
        self.assertNotIn("private-ref", json.dumps(data))
        self.assertNotEqual(coach["id"], lecture["id"])
        self.assertRegex(coach["id"], r"^[0-9a-f]{24}$")
        self.assertEqual(set(coach), {"id", "source", "title", "category", "start", "end",
                                     "recording", "transcript", "captions", "imported", "library"})
        self.assertEqual((coach["title"], coach["library"], coach["imported"]),
                         ("Coach Example", "822010", 2))
        self.assertEqual((lecture["category"], lecture["library"]), ("Session 7", "798153"))

    def test_no_private_urls_emails_or_unmatched_video_claim(self):
        for title in ("private@example.test", "https://example.test/secret", "1234567", None):
            with self.subTest(title=title):
                row = feed.item((*self.row[:4], title, "private-kind", True, False, False, 0))
                self.assertEqual(row["title"], "Coaching")
                self.assertEqual(row["category"], "Coaching meeting")
                self.assertIsNone(row["library"])

    def test_limits_never_return_partial_counts(self):
        with patch.object(feed, "MAX_ROWS", 1):
            self.results.return_value = [self.row, self.row]
            self.assertEqual(self.read(status=422), {"error": "narrow_period"})

    def test_refuses_nested_or_unmanaged_transaction(self):
        self.handle.in_atomic_block = True
        self.read(status=503)
        self.handle.in_atomic_block = False
        self.handle.get_autocommit.return_value = False
        self.read(status=503)
        self.db.transaction.assert_not_called()

    def test_database_error_is_sanitized(self):
        self.results.side_effect = psycopg.OperationalError("private details")
        self.assertEqual(self.read(status=503), {"error": "source_unavailable"})
