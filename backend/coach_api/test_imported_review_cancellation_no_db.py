"""Imported meeting cancellation without database or Microsoft side effects."""
from contextlib import nullcontext
from datetime import date, time
from inspect import unwrap
import json
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.test import RequestFactory, SimpleTestCase

from .graph_transport import GraphRequestError
from .imported_review_cancellation import (
    ImportedMeetingCancelConflict, _delete_verified_outlook_event, cancel,
)
from .models import CoachCalendarEvent, ImportedReviewInstance, ReviewBookingReschedule
from .review_rescheduling import historical_record, previous_bookings


class ImportedReviewCancellationTests(SimpleTestCase):
    owner = "coach@example.invalid"
    event_key = "imported-review:synthetic"

    def record(self, **changes):
        values = dict(
            pk=1, owner_email=self.owner, learner_id=42,
            event_key=self.event_key, event_type="progress-review",
            status=CoachCalendarEvent.STATUS_COMPLETED,
            sync_state=CoachCalendarEvent.SYNC_SYNCED,
            graph_event_id="regular-id", graph_immutable_event_id="stable-id",
            graph_organizer_email=self.owner, graph_web_link="https://example.invalid/event",
            meeting_link="https://example.invalid/join", meeting_provider="teams",
            scheduled_date=date(2027, 1, 15), scheduled_time=time(11),
            duration_minutes=60, pending_previous_date=None,
            pending_previous_time=None, pending_previous_duration_minutes=None,
            review_instance_id="", review_template_id="",
            review_completed_at="saved-completion", manager_signed_at="saved-signature",
            review_responses={"saved": "answer"}, save=Mock(),
        )
        values.update(changes)
        return SimpleNamespace(**values)

    def cancel_with_mocks(self, record, *, delete_error=None, overlay=None,
                          review_type="Personal Support Plan", **options):
        definition = {"instance": {"id": self.event_key, "learnerId": 42},
                      "historicalReview": {"id": 19, "type": review_type,
                                           "aptemReviewId": "synthetic"}}
        learner = SimpleNamespace(id=42)
        overlay_query = Mock()
        overlay_query.filter.return_value.first.return_value = overlay
        with patch("coach_api.views._imported_review_definition", return_value=definition), \
                patch("coach_api.views.fetch_caseload_dashboard_profiles", return_value=[learner]), \
                patch("coach_api.views.lock_learner_calendar"), \
                patch("coach_api.imported_review_cancellation.transaction.atomic", return_value=nullcontext()), \
                patch("coach_api.imported_review_cancellation.booking_for_imported_review", return_value=record), \
                patch("coach_api.reconciliation_links.for_calendar", return_value=None), \
                patch("coach_api.imported_meeting_ownership.required_for_record", return_value=False), \
                patch("coach_api.review_rescheduling.archive_booking") as archive, \
                patch("coach_api.views.stored_coach_meeting_snapshot", return_value={}), \
                patch.object(ImportedReviewInstance.objects, "select_for_update", return_value=overlay_query), \
                patch("coach_api.imported_review_cancellation._delete_verified_outlook_event",
                      side_effect=delete_error) as delete:
            result = cancel(self.owner, self.event_key, **options)
        return result, archive, delete

    def test_completed_review_meeting_can_be_cancelled_without_erasing_saved_work(self):
        record = self.record()
        result, archive, delete = self.cancel_with_mocks(record)
        self.assertIs(result, record)
        archive.assert_called_once()
        delete.assert_called_once_with(record)
        self.assertEqual(record.status, CoachCalendarEvent.STATUS_NOT_SCHEDULED)
        self.assertEqual(record.sync_state, CoachCalendarEvent.SYNC_CANCELLED)
        self.assertIsNone(record.scheduled_date)
        self.assertEqual(record.graph_event_id, "regular-id")
        self.assertEqual(record.review_completed_at, "saved-completion")
        self.assertEqual(record.manager_signed_at, "saved-signature")
        self.assertEqual(record.review_responses, {"saved": "answer"})
        record.save.assert_called_once()

    def test_scheduled_overlay_returns_to_not_scheduled_without_erasing_answers(self):
        record = self.record(status=CoachCalendarEvent.STATUS_SCHEDULED)
        overlay = SimpleNamespace(source_review_id=19, status=ImportedReviewInstance.STATUS_SCHEDULED,
                                  meeting_intelligence={}, answers={"saved": "answer"}, save=Mock())
        self.cancel_with_mocks(record, overlay=overlay, review_type="Progress Review")
        self.assertEqual(overlay.status, ImportedReviewInstance.STATUS_NOT_SCHEDULED)
        self.assertEqual(overlay.answers, {"saved": "answer"})
        overlay.save.assert_called_once_with(update_fields=["status", "updated_at"])

    def test_failed_outlook_delete_keeps_lms_booking(self):
        record = self.record(status=CoachCalendarEvent.STATUS_IN_PROGRESS)
        with self.assertRaises(ImportedMeetingCancelConflict):
            self.cancel_with_mocks(record, delete_error=ImportedMeetingCancelConflict("Outlook unavailable"))
        self.assertEqual(record.status, CoachCalendarEvent.STATUS_IN_PROGRESS)
        self.assertEqual(record.graph_event_id, "regular-id")
        self.assertEqual(record.scheduled_date, date(2027, 1, 15))
        record.save.assert_not_called()

    def test_release_disputed_past_psp_keeps_form_and_history_without_contacting_outlook(self):
        from datetime import datetime, timezone
        from .booking_reservations import booking_version
        record = self.record(scheduled_date=date(2020, 1, 15), sync_state="reconciliation",
                             operation_id="first", updated_at=datetime.now(timezone.utc))
        overlay = SimpleNamespace(source_review_id=19, status="in-progress", answers={"saved": "yes"}, save=Mock())
        _, archive, delete = self.cancel_with_mocks(record, overlay=overlay, release_version=booking_version(record))
        delete.assert_not_called()
        archive.assert_called_once()
        self.assertIsNone(record.scheduled_time)
        self.assertEqual(record.sync_state, "cancelled")
        self.assertEqual(overlay.status, "in-progress")
        overlay.save.assert_not_called()

    def test_other_coach_cannot_cancel_the_imported_meeting(self):
        record = self.record(owner_email="other@example.invalid")
        with self.assertRaises(ImportedMeetingCancelConflict):
            self.cancel_with_mocks(record)
        self.assertEqual(record.graph_event_id, "regular-id")
        record.save.assert_not_called()

    def test_repeat_cancel_does_not_delete_the_archived_meeting_again(self):
        record = self.record(status=CoachCalendarEvent.STATUS_NOT_SCHEDULED,
                             sync_state=CoachCalendarEvent.SYNC_CANCELLED,
                             scheduled_date=None, scheduled_time=None)
        result, archive, delete = self.cancel_with_mocks(record)
        self.assertIs(result, record)
        archive.assert_not_called()
        delete.assert_not_called()
        record.save.assert_not_called()

    def test_old_meeting_history_survives_a_new_provider_id(self):
        record = self.record(graph_event_id="new-meeting")
        archived = SimpleNamespace(graph_event_id="old-meeting",
                                   scheduled_date=date(2027, 1, 15),
                                   scheduled_time=time(11), duration_minutes=60,
                                   evidence_manifest={"provider": {"meetingLink": "old-link", "organizer": "old@example.invalid"}})
        query = Mock()
        query.order_by.return_value = [archived]
        with patch.object(ReviewBookingReschedule.objects, "filter", return_value=query) as lookup, \
                patch("coach_api.review_rescheduling.booking_fingerprint", return_value="current"), \
                patch("coach_api.review_rescheduling.transaction.atomic", return_value=nullcontext()):
            attempts = previous_bookings(record)
        self.assertEqual(attempts, [archived])
        self.assertNotIn("graph_event_id", lookup.call_args.kwargs)
        previous = historical_record(record, archived)
        self.assertEqual(previous.graph_event_id, "old-meeting")
        self.assertEqual((previous.meeting_link, previous.graph_organizer_email), ("old-link", "old@example.invalid"))
        self.assertEqual(previous.scheduled_date, date(2027, 1, 15))

    def test_immutable_id_is_used_and_missing_event_is_idempotent(self):
        record = self.record()
        with patch("coach_api.views.has_graph_credentials", return_value=True), \
                patch("coach_api.views.microsoft_graph_request",
                      side_effect=GraphRequestError("gone", status=404)) as graph:
            _delete_verified_outlook_event(record)
        graph.assert_called_once_with(
            "DELETE", "users/coach%40example.invalid/events/stable-id",
            extra_headers={"Prefer": 'IdType="ImmutableId"'},
        )

    def test_legacy_id_requires_translation_before_delete(self):
        record = self.record(graph_immutable_event_id="")
        with patch("coach_api.views.has_graph_credentials", return_value=True), \
                patch("coach_api.views.translate_outlook_event_id", side_effect=RuntimeError("missing")), \
                patch("coach_api.views.microsoft_graph_request") as graph:
            with self.assertRaises(ImportedMeetingCancelConflict):
                _delete_verified_outlook_event(record)
        graph.assert_not_called()

    def test_imported_timetable_cancel_routes_to_imported_meeting_action(self):
        from .views import coach_timetable_event_action

        request = RequestFactory().post('/coach_api/coach/timetable/events/action',
            data=json.dumps({'eventKey': self.event_key, 'action': 'cancel'}),
            content_type='application/json')
        event = {'eventKey': self.event_key, 'status': 'in-progress',
                 'bookingReserved': False, 'meetingLink': ''}
        with patch('coach_api.views.authenticated_coach_email', return_value=self.owner), \
                patch('coach_api.imported_review_cancellation.cancel') as cancel_meeting, \
                patch('coach_api.views.find_generated_timetable_event', return_value=(event, 'Coach')):
            response = unwrap(coach_timetable_event_action)(request)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content)['event'], event)
        cancel_meeting.assert_called_once_with(self.owner, self.event_key)
