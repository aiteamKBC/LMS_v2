"""An Aptem Gateway booking retains the exact source and calendar identity."""

from contextlib import nullcontext
from datetime import date, time
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.test import SimpleTestCase

from coach_api import views
from .imported_booking import reserve_imported_booking


class GatewayReservationTests(SimpleTestCase):
    def setUp(self):
        self.event = {
            "eventKey": "imported-review:gateway-1", "source": "progress-review",
            "reviewSource": "aptem", "importedReviewType": "Gateway Review",
            "learnerId": "20", "reviewId": "30",
        }
        self.source = {
            "id": 30, "learner_id": 20, "aptem_review_id": "gateway-1",
            "review_type": "Gateway Review", "status": "Not Scheduled", "completed_date": None,
        }
        self.row = SimpleNamespace(
            pk=10, event_key=self.event["eventKey"], owner_email="coach@example.invalid",
            learner_id=20, event_type="progress-review", status="not-scheduled", sync_state="pending",
            scheduled_date=None, scheduled_time=None, duration_minutes=60,
            review_instance_id="", review_template_id="", idempotency_key=self.event["eventKey"],
        )
        self.desired = (date(2099, 2, 2), time(10), 60)
        self.candidate = SimpleNamespace(**vars(self.row))
        self.candidate.scheduled_date, self.candidate.scheduled_time, self.candidate.duration_minutes = self.desired

    def reserve(self, expected=(None, None, 60)):
        overlay = Mock()
        overlay.filter.return_value.filter.return_value = []
        calendar = Mock()
        calendar.get.return_value = self.row
        with patch.object(views, "lock_learner_calendar"), \
                patch("learner_api.imported_booking.transaction.atomic", return_value=nullcontext()), \
                patch.object(views.CoachCalendarEvent.objects, "select_for_update", return_value=calendar), \
                patch.object(views.ImportedReviewInstance.objects, "select_for_update", return_value=overlay), \
                patch("coach_api.review_reconciliation.read_source", return_value=self.source) as read, \
                patch.object(views, "persist_calendar_sync_reservation", return_value=self.row) as persist:
            result = reserve_imported_booking(self.candidate, self.event, expected)
            read.assert_called_once_with("30", lock=True)
            return result, persist

    def test_reserves_the_owned_gateway_and_reuses_the_record_on_a_synced_retry(self):
        result, persist = self.reserve()
        self.assertEqual(result, (self.row, True))
        self.assertEqual((self.row.scheduled_date, self.row.scheduled_time, self.row.duration_minutes), self.desired)
        persist.assert_called_once_with(self.row, review_event=self.event)

        self.row.sync_state = "synced"
        result, persist = self.reserve()
        self.assertEqual(result, (self.row, False))
        persist.assert_not_called()

    def test_refuses_another_learner_or_a_changed_or_started_source(self):
        for changes in ({"learner_id": 21}, {"review_type": "Progress Review"},
                        {"status": "In Progress"}, {"completed_date": date(2099, 1, 9)}):
            with self.subTest(changes=changes), patch.dict(self.source, changes):
                with self.assertRaisesRegex(views.LearnerCalendarConflict, "Only an unstarted"):
                    self.reserve()
                self.assertIsNone(self.row.scheduled_date)
