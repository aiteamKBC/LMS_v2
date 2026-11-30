"""Containment tests for Completion while replacement persistence is undecided."""
import json
from datetime import datetime, timedelta, timezone
from io import StringIO
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.core.management import call_command
from django.test import RequestFactory, SimpleTestCase

from login import permissions

from . import completion_api as api
from . import completion_policy as policy
from . import completion_reminders as worker
from .completion_status import completion_summary


NOW = datetime(2026, 10, 24, 12, tzinfo=timezone.utc)
OWNER = "coach@example.invalid"


class CompletionPolicyEvidenceTests(SimpleTestCase):
    """Historical policy remains readable; runtime storage stays disabled."""

    def test_elapsed_hour_policy_is_unchanged(self):
        for hours, stage in ((23.999, None), (24, 24), (71.999, 24), (72, 72)):
            self.assertEqual(policy.stage_for(NOW - timedelta(hours=hours), NOW), stage)

    def test_status_policy_is_unchanged(self):
        self.assertEqual(policy.completion_state("Completed"), "completed")
        self.assertEqual(policy.completion_state("Awaiting Signature"), "awaiting-signature")
        self.assertEqual(policy.completion_state("In Progress"), "action-required")


class CompletionContainmentTests(SimpleTestCase):
    def test_worker_does_not_scan_write_or_send(self):
        source_reader = Mock(side_effect=AssertionError("source scan forbidden"))
        sender = Mock(side_effect=AssertionError("delivery forbidden"))

        result = worker.run(NOW - timedelta(days=7), write=True, send=True,
                            site_url="https://example.invalid",
                            source_reader=source_reader, sender=sender)

        self.assertFalse(result["available"])
        self.assertTrue(result["writeRequested"])
        self.assertTrue(result["sendRequested"])
        source_reader.assert_not_called()
        sender.assert_not_called()

    def test_summary_is_explicitly_unavailable_without_querying(self):
        value = completion_summary(SimpleNamespace())
        self.assertEqual(value["state"], "unavailable")
        self.assertFalse(value["available"])
        self.assertEqual(value["reason"], "completion_persistence_unavailable")

    def test_management_command_reports_disabled_state(self):
        out = StringIO()
        call_command("process_coaching_completion_reminders", "--since", "2026-10-01",
                     "--reconcile", "--send", "--site-url", "https://example.invalid",
                     stdout=out)
        payload = json.loads(out.getvalue())
        self.assertFalse(payload["available"])
        self.assertEqual(payload["accepted"], 0)

    def test_authenticated_api_preserves_contract_and_refuses_writes(self):
        factory = RequestFactory()
        staff = SimpleNamespace(id=1, email=OWNER, access="coach", access_extra="")

        def authenticate(request):
            request.login_account = SimpleNamespace(subject_id=1, subject_type="staff", role="staff")
            return request.login_account

        with patch.object(permissions, "authenticate_request", side_effect=authenticate), \
                patch.object(permissions, "_accesses_of", return_value=frozenset({"coach"})), \
                patch.object(api, "_staff", return_value=staff):
            get_response = api.completion_notifications(factory.get("/completion"))
            get_payload = json.loads(get_response.content)
            self.assertEqual(get_response.status_code, 200)
            self.assertEqual(get_payload["items"], [])
            self.assertFalse(get_payload["available"])

            post = factory.post("/completion", "{}", content_type="application/json")
            post._dont_enforce_csrf_checks = True
            post_response = api.completion_notifications(post)
            self.assertEqual(post_response.status_code, 409)
            self.assertFalse(json.loads(post_response.content)["available"])

            viewed = api.completion_notifications(factory.get(
                "/completion", {"viewAsCoach": "other@example.invalid"}))
            self.assertEqual(viewed.status_code, 403)
