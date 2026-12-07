"""Personal Support Plan booking eligibility without database or Graph calls."""
from datetime import date, time
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from .personal_support_booking import booking_state
from .review_sources import apply_imported_state


class PersonalSupportBookingStateTests(SimpleTestCase):
    owner = "coach@example.invalid"
    learner = SimpleNamespace(id=42)

    def review(self, status="in-progress", **changes):
        return {"type": "Personal Support Plan", "status": status,
                "completedDate": None, **changes}

    def record(self, **changes):
        values = {
            "pk": 1,
            "owner_email": self.owner, "learner_id": self.learner.id,
            "event_type": "progress-review", "review_instance_id": None,
            "review_template_id": None, "status": "scheduled",
            "sync_state": "synced", "graph_event_id": "graph-meeting",
            "meeting_link": "https://example.invalid/meeting", "graph_web_link": "",
            "event_key": "imported-review:synthetic", "scheduled_date": date(2027, 1, 15),
            "scheduled_time": time(10), "duration_minutes": 60,
            "meeting_provider": "teams", "owner_name": "Example Coach",
            "review_responses": {}, "notes": "",
        }
        values.update(changes)
        return SimpleNamespace(**values)

    def state(self, review=None, overlay=None, record=None, *, preview_only=False):
        with patch("coach_api.personal_support_booking.booking_for_imported_review", return_value=record), \
                patch("coach_api.views.calendar_record_has_launch_url", return_value=True):
            return booking_state(self.owner, self.learner, review or self.review(), overlay,
                                 preview_only=preview_only)[1]

    def test_in_progress_import_without_meeting_can_book_and_keeps_review_status(self):
        overlay = SimpleNamespace(status="in-progress", completed_at=None)
        state = self.state(overlay=overlay)
        self.assertTrue(state["canBook"])
        self.assertFalse(state["booked"])
        self.assertFalse(state["canReschedule"])
        self.assertEqual(state["status"], "in-progress")

    def test_pending_first_booking_can_retry_without_creating_another_meeting(self):
        record = self.record(graph_event_id=None, meeting_link="", sync_state="failed")
        state = self.state(record=record)
        self.assertTrue(state["canBook"])
        self.assertTrue(state["reserved"])
        self.assertFalse(state["booked"])

    def test_confirmed_meeting_does_not_reopen_booking_or_demote_in_progress_form(self):
        state = self.state(overlay=SimpleNamespace(status="in-progress", completed_at=None),
                           record=self.record())
        self.assertTrue(state["booked"])
        self.assertFalse(state["canBook"])
        self.assertFalse(state["canReschedule"])
        self.assertEqual(state["status"], "in-progress")

    def test_calendar_read_keeps_started_support_status_without_a_local_form(self):
        event = {"sourceStatus": "in-progress", "status": "in-progress",
                 "importedReviewType": "Personal Support Plan", "ownerEmail": self.owner}
        result = apply_imported_state(event, self.record(), compact=True)
        self.assertEqual(result["status"], "in-progress")
        self.assertEqual(result["bookingStatus"], "scheduled")
        self.assertTrue(result["invited"])

        other_review = apply_imported_state(
            {**event, "importedReviewType": "Progress Review"}, self.record(), compact=True)
        self.assertEqual(other_review["status"], "scheduled")

    def test_completed_and_preview_plans_remain_unbookable(self):
        self.assertFalse(self.state(review=self.review("completed"))["canBook"])
        self.assertFalse(self.state(overlay=SimpleNamespace(status="awaiting-signature", completed_at=None))["canBook"])
        self.assertFalse(self.state(preview_only=True)["canBook"])
