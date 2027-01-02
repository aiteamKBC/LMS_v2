"""Personal Support Plan booking eligibility without database or Graph calls."""
from contextlib import nullcontext
from datetime import date, time, timedelta
from types import SimpleNamespace
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

from django.test import RequestFactory, SimpleTestCase
from django.utils import timezone

from . import views
from .booking_reservations import occupied_calendar_slots
from .booking_availability import ensure_coach_calendar_available
from .graph_transport import GraphRequestError
from .models import CoachCalendarEvent
from .personal_support_booking import booking_state, book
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
            "graph_organizer_email": self.owner, "graph_immutable_event_id": "",
            "meeting_link": "https://example.invalid/meeting", "graph_web_link": "",
            "event_key": "imported-review:synthetic", "scheduled_date": date(2027, 1, 15),
            "scheduled_time": time(10), "duration_minutes": 60,
            "meeting_provider": "teams", "owner_name": "Example Coach",
            "review_responses": {}, "notes": "",
            "review_completed_at": None, "manager_signed_at": None,
            "pending_previous_date": None, "pending_previous_time": None,
            "pending_previous_duration_minutes": None,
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

    def test_gateway_booking_is_form_independent_but_requires_an_active_owned_review(self):
        gateway = self.review(status="Not Scheduled", type=" Gateway Review ", modernVisibility="current")
        self.assertTrue(self.state(gateway)["canBook"])
        self.assertFalse(self.state({**gateway, "status": "In Progress"})["canBook"])
        self.assertFalse(self.state({**gateway, "modernVisibility": "absent"})["canBook"])
        self.assertFalse(self.state(gateway, preview_only=True)["canBook"])
        self.assertTrue(self.state(gateway, record=self.record(owner_email="other@example.invalid"))["conflict"])

    def test_gateway_graph_payload_keeps_the_gateway_title_and_existing_participant_policy(self):
        record = self.record(learner_email="learner@example.invalid", learner_name="Example Learner",
                             event_type="progress-review", target_date=date(2027, 1, 15))
        event = {"source": "progress-review", "importedReviewType": "Gateway Review", "title": "Gateway Review",
                 "employerEmail": "employer@example.invalid"}
        with patch.object(views, "get_graph_settings", return_value={"timezone": "GMT Standard Time"}):
            payload = views.build_graph_event_payload(record, event)
        self.assertEqual(payload["subject"], "Gateway Review - Example Learner")
        self.assertEqual(payload["onlineMeetingProvider"], "teamsForBusiness")
        self.assertEqual([item["emailAddress"]["address"] for item in payload["attendees"]],
                         ["learner@example.invalid", self.owner])

    def test_coach_gateway_booking_refuses_a_learner_outside_their_caseload(self):
        definition = {
            "instance": {"id": "imported-review:gateway", "learnerId": self.learner.id},
            "historicalReview": self.review(status="Not Scheduled", type="Gateway Review"),
            "booking": {"canBook": True},
        }
        request = RequestFactory().post("/coach_api/review-instances/imported-review:gateway/book/")
        with patch.object(views, "authenticated_coach_email", return_value=self.owner), \
                patch.object(views, "fetch_caseload_dashboard_profiles", return_value=[]), \
                patch.object(views, "synchronize_reserved_calendar_event") as graph:
            response = book(request, definition["instance"]["id"], definition)
        self.assertEqual(response.status_code, 404)
        graph.assert_not_called()

    def test_pending_first_booking_can_retry_without_creating_another_meeting(self):
        record = self.record(graph_event_id=None, meeting_link="", sync_state="failed")
        state = self.state(record=record)
        self.assertTrue(state["canBook"])
        self.assertTrue(state["reserved"])
        self.assertFalse(state["booked"])

    def test_confirmed_outlook_cancellation_allows_new_schedule_without_resetting_plan(self):
        released = self.record(status="not-scheduled", sync_state="cancelled",
                               scheduled_date=None, scheduled_time=None)
        state = self.state(overlay=SimpleNamespace(status="in-progress", completed_at=None),
                           record=released)
        self.assertTrue(state["canBook"])
        self.assertFalse(state["canReschedule"])
        self.assertFalse(state["reserved"])
        self.assertEqual(state["status"], "in-progress")

    def test_in_progress_plan_can_reschedule_future_meeting_without_demoting_form(self):
        future = timezone.now().astimezone(ZoneInfo("Europe/London")).date() + timedelta(days=30)
        state = self.state(overlay=SimpleNamespace(status="in-progress", completed_at=None),
                           record=self.record(scheduled_date=future))
        self.assertTrue(state["booked"])
        self.assertFalse(state["canBook"])
        self.assertTrue(state["canReschedule"])
        self.assertEqual(state["status"], "in-progress")

    def test_past_or_completed_meeting_cannot_be_moved(self):
        past = date(2020, 1, 15)
        self.assertFalse(self.state(record=self.record(scheduled_date=past))["canReschedule"])
        self.assertFalse(self.state(record=self.record(review_completed_at=timezone.now()))["canReschedule"])
        self.assertFalse(self.state(record=self.record(manager_signed_at=timezone.now()))["canReschedule"])

    def test_previous_slot_stays_occupied_until_provider_confirmation(self):
        record = self.record(pending_previous_date=date(2027, 1, 14),
                             pending_previous_time=time(11), pending_previous_duration_minutes=30,
                             sync_state="failed")
        self.assertEqual(occupied_calendar_slots(record), (
            (date(2027, 1, 15), time(10), 60),
            (date(2027, 1, 14), time(11), 30),
        ))

        query = Mock()
        query.filter.return_value = query
        query.exclude.return_value = query
        query.only.return_value = [record]
        with patch.object(views.CoachCalendarEvent.objects, "filter", return_value=query):
            with self.assertRaises(views.LearnerCalendarConflict):
                ensure_coach_calendar_available(self.owner, date(2027, 1, 14), time(11), 30)
            record.pending_previous_date = None
            ensure_coach_calendar_available(self.owner, date(2027, 1, 14), time(11), 30)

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

    def test_cancelled_appointment_is_unbooked_while_plan_stays_in_progress(self):
        event = {"sourceStatus": "in-progress", "status": "in-progress",
                 "importedReviewType": "Personal Support Plan", "ownerEmail": self.owner}
        record = self.record(status="not-scheduled", sync_state="cancelled",
                             scheduled_date=None, scheduled_time=None)
        overlay = SimpleNamespace(source_review_id=19, owner_email=self.owner,
                                  status="in-progress", completed_at=None)
        result = apply_imported_state(event, record, overlay, compact=True)
        self.assertEqual(result["status"], "not-scheduled")
        self.assertEqual(result["localStatus"], "in-progress")
        self.assertFalse(result["bookingReserved"])
        self.assertFalse(result["invited"])
        self.assertEqual(result["meetingLink"], "")

    def test_cancelled_meeting_keeps_completed_review_status(self):
        event = {"sourceStatus": "in-progress", "status": "in-progress",
                 "importedReviewType": "Progress Review", "ownerEmail": self.owner}
        record = self.record(status="not-scheduled", sync_state="cancelled",
                             scheduled_date=None, scheduled_time=None)
        overlay = SimpleNamespace(source_review_id=19, owner_email=self.owner,
                                  status="completed", completed_at=timezone.now())
        result = apply_imported_state(event, record, overlay, compact=True)
        self.assertEqual(result["status"], "completed")
        self.assertFalse(result["bookingReserved"])
        self.assertEqual(result["meetingLink"], "")

    def test_completed_and_preview_plans_remain_unbookable(self):
        self.assertFalse(self.state(review=self.review("completed"))["canBook"])
        self.assertFalse(self.state(overlay=SimpleNamespace(status="awaiting-signature", completed_at=None))["canBook"])
        self.assertFalse(self.state(preview_only=True)["canBook"])

    def test_moved_outlook_event_is_patched_by_verified_new_id(self):
        record = self.record(graph_event_id="old-id", meeting_link="https://example.invalid/meeting")
        record.graph_immutable_event_id = ""
        calls = []

        def graph(method, path, *, payload=None, extra_headers=None):
            calls.append((method, path))
            if method == "PATCH" and path.endswith("/events/old-id"):
                raise GraphRequestError("Moved", status=404)
            if path.endswith("/translateExchangeIds"):
                source = payload["inputIds"][0]
                return {"value": [{"sourceId": source,
                                   "targetId": "stable-id" if source == "old-id" else "new-id"}]}
            if method == "GET" and path.endswith("/events/new-id?$select=id,onlineMeeting"):
                return {"id": "new-id", "onlineMeeting": {"joinUrl": record.meeting_link}}
            if method == "PATCH" and path.endswith("/events/new-id"):
                return {"id": "new-id", "onlineMeeting": {"joinUrl": record.meeting_link}}
            if method == "GET" and path.endswith("/events/new-id?$select=id"):
                return {"id": "stable-id"}
            raise AssertionError((method, path))

        with patch.object(views, "has_graph_credentials", return_value=True), \
                patch.object(views, "with_progress_review_employer", side_effect=lambda _record, event: event), \
                patch.object(views, "build_graph_event_payload", return_value={
                    "subject": "PSP", "start": {}, "end": {}}), \
                patch.object(views, "microsoft_graph_request", side_effect=graph), \
                patch.object(views, "apply_teams_meeting_options") as options:
            warning = views.sync_calendar_event_to_graph(record, {
                "source": "progress-review", "importedReviewType": "Personal Support Plan"})

        self.assertEqual(warning, "")
        self.assertEqual(record.graph_event_id, "new-id")
        self.assertEqual(record.graph_immutable_event_id, "stable-id")
        self.assertIn(("PATCH", "users/coach%40example.invalid/events/new-id"), calls)
        self.assertFalse(any(method == "POST" and path.endswith("/events") for method, path in calls))
        options.assert_not_called()

    def test_moved_outlook_event_with_different_teams_link_is_rejected(self):
        record = self.record(graph_event_id="old-id", graph_immutable_event_id="stable-id")

        def graph(method, path, *, payload=None, extra_headers=None):
            if path.endswith("/translateExchangeIds"):
                return {"value": [{"sourceId": "stable-id", "targetId": "new-id"}]}
            return {"id": "new-id", "onlineMeeting": {"joinUrl": "https://example.invalid/other"}}

        with patch.object(views, "microsoft_graph_request", side_effect=graph):
            with self.assertRaisesRegex(RuntimeError, "could not be matched"):
                views.moved_outlook_event_id(record, self.owner)

    def test_failed_reschedule_keeps_former_slot_reserved(self):
        future = timezone.now().astimezone(ZoneInfo("Europe/London")).date() + timedelta(days=30)
        record = self.record(scheduled_date=future)
        review = self.review(id=7, modernVisibility="current")
        definition = {
            "instance": {"id": record.event_key, "learnerId": self.learner.id},
            "historicalReview": review,
            "booking": {"canReschedule": True, "booked": True},
        }
        payload = {
            "scheduledDate": future.isoformat(), "scheduledTime": "11:00",
            "durationMinutes": 60, "timezoneOffsetMinutes": 0,
            "expectedBooking": {"scheduledDate": future.isoformat(),
                                "scheduledTime": "10:00", "durationMinutes": 60},
        }
        request = RequestFactory().patch("/coach_api/review-instances/imported-review:synthetic/book/",
                                         data=payload, content_type="application/json")
        overlay_query = Mock()
        overlay_query.filter.return_value.first.return_value = SimpleNamespace(
            status="in-progress", completed_at=None)
        event = {"reviewSource": "aptem", "learnerId": self.learner.id,
                 "source": "progress-review", "importedReviewType": "Personal Support Plan"}

        def failed_sync(_pk, _event):
            record.sync_state = "failed"
            return record, "Microsoft did not confirm the update.", True

        with patch.object(views, "authenticated_coach_email", return_value=self.owner), \
                patch.object(views, "fetch_caseload_dashboard_profiles", return_value=[self.learner]), \
                patch.object(views, "_imported_review_definition", return_value=definition), \
                patch.object(views, "coach_learner_personal_calendar_conflicts", return_value=False), \
                patch.object(views, "find_generated_timetable_event", return_value=(event, "Coach")), \
                patch.object(views, "persist_calendar_sync_reservation", side_effect=lambda row, **_kw: row), \
                patch.object(views, "synchronize_reserved_calendar_event", side_effect=failed_sync), \
                patch.object(views, "lock_learner_calendar"), \
                patch("coach_api.personal_support_booking.transaction.atomic", return_value=nullcontext()), \
                patch("coach_api.personal_support_booking.booking_for_imported_review", return_value=record), \
                patch("coach_api.personal_support_booking.booking_state",
                      return_value=(record, {"canReschedule": True, "booked": True})), \
                patch("coach_api.booking_availability.ensure_coach_review_slot_available"), \
                patch("coach_api.booking_hours.validate_review_interval"), \
                patch.object(views.ImportedReviewInstance.objects, "select_for_update",
                             return_value=overlay_query), \
                patch.object(views.CoachCalendarEvent.objects, "filter") as release:
            response = book(request, record.event_key, definition)

        self.assertEqual(response.status_code, 502)
        self.assertEqual((record.pending_previous_date, record.pending_previous_time,
                          record.pending_previous_duration_minutes),
                         (future, time(10), 60))
        self.assertEqual((record.scheduled_date, record.scheduled_time),
                         (future, time(11)))
        release.assert_not_called()

    def test_rebooking_verified_deleted_meeting_uses_new_graph_operation(self):
        future = timezone.now().astimezone(ZoneInfo("Europe/London")).date() + timedelta(days=30)
        record = self.record(status="not-scheduled", sync_state="cancelled",
                             scheduled_date=None, scheduled_time=None, save=Mock())
        old_operation = "old-operation"
        record.operation_id = old_operation
        review = self.review(id=7, modernVisibility="current")
        definition = {"instance": {"id": record.event_key, "learnerId": self.learner.id},
                      "historicalReview": review,
                      "booking": {"canBook": True, "booked": False}}
        payload = {"scheduledDate": future.isoformat(), "scheduledTime": "11:00",
                   "durationMinutes": 30, "timezoneOffsetMinutes": 0}
        request = RequestFactory().post("/coach_api/review-instances/imported-review:synthetic/book/",
                                        data=payload, content_type="application/json")
        overlay_query = Mock()
        overlay_query.filter.return_value.first.return_value = SimpleNamespace(
            status="in-progress", completed_at=None)
        event = {"reviewSource": "aptem", "learnerId": self.learner.id,
                 "source": "progress-review", "importedReviewType": "Personal Support Plan"}

        def confirmed_sync(_pk, _event):
            self.assertEqual(record.graph_event_id, "")
            self.assertEqual(record.meeting_link, "")
            record.sync_state = "synced"
            record.graph_event_id = "replacement-id"
            record.meeting_link = "https://example.invalid/new-meeting"
            return record, "", True

        with patch.object(views, "authenticated_coach_email", return_value=self.owner), \
                patch.object(views, "fetch_caseload_dashboard_profiles", return_value=[self.learner]), \
                patch.object(views, "_imported_review_definition", return_value=definition), \
                patch.object(views, "coach_learner_personal_calendar_conflicts", return_value=False), \
                patch.object(views, "find_generated_timetable_event", return_value=(event, "Coach")), \
                patch.object(views, "persist_calendar_sync_reservation", side_effect=lambda row, **_kw: row), \
                patch.object(views, "synchronize_reserved_calendar_event", side_effect=confirmed_sync), \
                patch.object(views, "calendar_record_has_launch_url", return_value=True), \
                patch.object(views, "lock_learner_calendar"), \
                patch("coach_api.personal_support_booking.transaction.atomic", return_value=nullcontext()), \
                patch("coach_api.personal_support_booking.booking_for_imported_review", return_value=record), \
                patch("coach_api.personal_support_booking.booking_state",
                      return_value=(record, {"canBook": True, "booked": False})), \
                patch("coach_api.booking_availability.ensure_coach_review_slot_available"), \
                patch("coach_api.booking_hours.validate_review_interval"), \
                patch.object(views.ImportedReviewInstance.objects, "select_for_update",
                             return_value=overlay_query):
            response = book(request, record.event_key, definition)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(record.status, CoachCalendarEvent.STATUS_SCHEDULED)
        self.assertNotEqual(record.operation_id, old_operation)
        self.assertEqual((record.scheduled_date, record.scheduled_time), (future, time(11)))
        record.save.assert_called_once_with(update_fields=["operation_id", "status", "graph_event_id",
            "graph_immutable_event_id", "graph_organizer_email", "graph_web_link",
            "meeting_link", "meeting_provider", "updated_at"])
