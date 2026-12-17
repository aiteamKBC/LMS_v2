"""Support booking boundaries through the real views, with DB/Graph doubles."""
import json
from datetime import date, time
from inspect import unwrap
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.test import RequestFactory, SimpleTestCase

from . import views
from .booking_availability import (
    CoachAvailabilityUnavailable, ensure_coach_calendar_available, ensure_coach_support_slot_available,
)
from .booking_hours import validate_coach_session_start, validate_review_interval
from .models import CoachCalendarEvent


class CoachSessionBookingHoursTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.learner = SimpleNamespace(id=7, username="Example Learner", email="learner@example.invalid")
        self.record = CoachCalendarEvent(
            pk=1, event_key="support:7:1", event_type="student-support",
            owner_email="coach@example.invalid", owner_name="Example Coach",
            learner_id=7, scheduled_date=date(2099, 1, 5), scheduled_time=time(10),
            duration_minutes=60, status=CoachCalendarEvent.STATUS_SCHEDULED,
        )
        self.record.save = Mock()
        self.event = {"eventKey": self.record.event_key, "source": "student-support",
                      "learnerId": "7", "targetDate": "2099-01-05"}
        self.mocks = {}
        values = {
            "fetch_caseload_learner_profiles": [self.learner],
            "fetch_owner_active_learner_profiles": [self.learner],
            "build_learner_profile_map": {7: self.learner},
            "fetch_owner_name": "Example Coach",
            "coach_learner_personal_calendar_conflicts": [],
            "find_catchup_calendar_record": (None, "Example Coach"),
            "find_catchup_template_event": (None, "Example Coach"),
            "find_generated_timetable_event": (self.event, "Example Coach"),
            "reserve_coach_calendar_booking": (self.record, True),
            "persist_calendar_sync_reservation": self.record,
            "synchronize_reserved_calendar_event": (self.record, "", True),
            "build_booked_calendar_event": self.event,
            "build_catchup_calendar_event": self.event,
            "overlay_calendar_record": self.event,
            "calendar_record_has_launch_url": True,
        }
        for name, value in values.items():
            patcher = patch.object(views, name, return_value=value)
            self.mocks[name] = patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch("coach_api.booking_availability.ensure_coach_support_slot_available")
        self.support_availability = patcher.start()
        self.addCleanup(patcher.stop)
        patcher = patch("coach_api.booking_availability.ensure_coach_outlook_available")
        self.catchup_availability = patcher.start()
        self.addCleanup(patcher.stop)
        patcher = patch.object(CoachCalendarEvent, "objects")
        self.manager = patcher.start()
        self.addCleanup(patcher.stop)
        self.manager.filter.return_value.first.return_value = None
        self.manager.filter.return_value.only.return_value.first.return_value = None
        self.manager.filter.return_value.exclude.return_value.exclude.return_value.first.return_value = None
        self.manager.get_or_create.return_value = (self.record, False)

    def request(self, action, at, *, source="student-support", day="2099-01-05", offset=0):
        payload = {"learnerId": 7, "sessionType": source, "eventKey": self.record.event_key,
                   "scheduledDate": day, "scheduledTime": at, "durationMinutes": 60,
                   "timezoneOffsetMinutes": offset}
        request = self.factory.post(f"/coach_api/coach/timetable/events/{action}",
                                    json.dumps(payload), content_type="application/json",
                                    HTTP_IDEMPOTENCY_KEY="synthetic-booking")
        request.coach_id = "synthetic-coach"
        request.coach_email = "coach@example.invalid"
        view = views.coach_timetable_book_event if action == "book" else views.coach_timetable_schedule_event
        return unwrap(view)(request)

    def assert_no_booking_write(self):
        self.manager.get_or_create.assert_not_called()
        self.mocks["reserve_coach_calendar_booking"].assert_not_called()
        self.mocks["persist_calendar_sync_reservation"].assert_not_called()
        self.mocks["synchronize_reserved_calendar_event"].assert_not_called()
        self.record.save.assert_not_called()

    def test_new_bookings_reject_before_nine_in_winter_and_summer_regardless_of_browser_offset(self):
        for source in ("catch-up", "student-support"):
            for day in ("2099-01-05", "2099-07-06"):
                for at in ("08:00", "08:30", "08:59"):
                    for offset in (0, -60, -180):
                        with self.subTest(source=source, day=day, at=at, offset=offset):
                            response = self.request("book", at, source=source, day=day, offset=offset)
                            self.assertEqual(response.status_code, 400)
                            self.assertIn("09:00 UK time", response.content.decode())
                            self.assert_no_booking_write()

    def test_new_bookings_accept_nine_and_nine_thirty_and_keep_later_hours(self):
        for source in ("catch-up", "student-support"):
            for at in ("09:00", "09:30", "18:00"):
                with self.subTest(source=source, at=at):
                    response = self.request("book", at, source=source, offset=-180)
                    self.assertEqual(response.status_code, 201)
                    self.assertEqual(self.mocks["reserve_coach_calendar_booking"].call_args.kwargs["scheduled_time"], time.fromisoformat(at))
                    self.assertEqual(self.mocks["reserve_coach_calendar_booking"].call_args.kwargs["session_type"], source)

    def test_catchup_template_rejects_before_nine_before_creating_placeholder(self):
        self.mocks["find_catchup_template_event"].return_value = (self.event, "Example Coach")
        response = self.request("schedule", "08:59", source="catch-up")
        self.assertEqual(response.status_code, 400)
        self.assert_no_booking_write()

    def test_existing_catchup_rejects_move_before_nine_without_changing_record(self):
        self.record.event_type = "catch-up"
        self.mocks["find_catchup_calendar_record"].return_value = (self.record, "Example Coach")
        response = self.request("schedule", "08:00", source="catch-up")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.record.scheduled_time, time(10))
        self.assert_no_booking_write()

    def test_support_reschedule_rejects_before_nine_without_changing_record(self):
        self.mocks["find_catchup_calendar_record"].return_value = (self.record, "Example Coach")
        response = self.request("schedule", "08:30")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.record.scheduled_time, time(10))
        self.assert_no_booking_write()

    def test_support_booking_rejects_unavailable_coach_before_reserving(self):
        self.support_availability.side_effect = views.LearnerCalendarConflict("Coach unavailable")
        response = self.request("book", "10:00")
        self.assertEqual(response.status_code, 409)
        self.assertIn("Coach unavailable", response.content.decode())
        self.support_availability.assert_called_once_with(
            "coach@example.invalid", date(2099, 1, 5), time(10), 60,
        )
        self.assert_no_booking_write()

    def test_support_booking_fails_closed_when_outlook_cannot_be_checked(self):
        self.support_availability.side_effect = CoachAvailabilityUnavailable("Could not check the coach calendar.")
        response = self.request("book", "10:00")
        self.assertEqual(response.status_code, 503)
        self.assert_no_booking_write()

    def test_busy_outlook_time_blocks_new_and_template_catchups_before_any_write(self):
        self.catchup_availability.side_effect = views.LearnerCalendarConflict("Coach is busy")
        self.mocks["find_catchup_template_event"].return_value = (self.event, "Example Coach")
        for action in ("book", "schedule"):
            with self.subTest(action=action):
                response = self.request(action, "10:30", source="catch-up")
                self.assertEqual(response.status_code, 409)
                self.assert_no_booking_write()

    def test_unavailable_outlook_keeps_existing_catchup_at_original_time(self):
        self.record.event_type = "catch-up"
        self.mocks["find_catchup_calendar_record"].return_value = (self.record, "Example Coach")
        self.catchup_availability.side_effect = CoachAvailabilityUnavailable("Calendar unavailable")
        self.assertEqual(self.request("schedule", "11:00", source="catch-up").status_code, 503)
        self.assertEqual(self.record.scheduled_time, time(10))
        self.assert_no_booking_write()

    def test_support_reschedule_checks_coach_before_changing_record(self):
        self.mocks["find_catchup_calendar_record"].return_value = (self.record, "Example Coach")
        self.support_availability.side_effect = views.LearnerCalendarConflict("Coach unavailable")
        response = self.request("schedule", "11:00")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.record.scheduled_time, time(10))
        self.support_availability.assert_called_once_with(
            "coach@example.invalid", date(2099, 1, 5), time(11), 60, record=self.record,
        )
        self.assert_no_booking_write()

    def test_support_unchanged_reschedule_does_not_recheck_its_own_outlook_event(self):
        self.mocks["find_catchup_calendar_record"].return_value = (self.record, "Example Coach")
        response = self.request("schedule", "10:00")
        self.assertEqual(response.status_code, 200)
        self.support_availability.assert_not_called()

    def test_coach_support_booking_marks_invitation_as_coach_scheduled(self):
        response = self.request("book", "10:00")
        self.assertEqual(response.status_code, 201)
        self.assertEqual(
            self.mocks["synchronize_reserved_calendar_event"].call_args.args[1]["_bookingInitiator"],
            "coach",
        )

    def test_coach_support_reschedule_marks_new_invitation_as_coach_scheduled(self):
        self.mocks["find_catchup_calendar_record"].return_value = (self.record, "Example Coach")
        response = self.request("schedule", "11:00")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            self.mocks["synchronize_reserved_calendar_event"].call_args.args[1]["_bookingInitiator"],
            "coach",
        )

    def test_support_generated_path_also_rejects_before_nine(self):
        self.manager.filter.return_value.only.return_value.first.return_value = self.record
        response = self.request("schedule", "08:30")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.record.scheduled_time, time(10))
        self.assert_no_booking_write()

    def test_all_schedule_paths_accept_nine(self):
        for path in ("catchup-template", "catchup-existing", "student-support"):
            with self.subTest(path=path):
                self.record.event_type = "student-support" if path == "student-support" else "catch-up"
                self.mocks["find_catchup_calendar_record"].return_value = (None if path == "catchup-template" else self.record, "Example Coach")
                self.mocks["find_catchup_template_event"].return_value = (self.event if path == "catchup-template" else None, "Example Coach")
                response = self.request("schedule", "09:00", source=self.record.event_type)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(self.record.scheduled_time, time(9))

    def test_existing_early_booking_can_retry_same_slot(self):
        for source in ("catch-up", "student-support"):
            with self.subTest(source=source):
                self.record.event_type = source
                self.record.scheduled_time = time(8)
                self.manager.filter.return_value.only.return_value.first.return_value = self.record
                self.mocks["find_catchup_calendar_record"].return_value = (self.record, "Example Coach")
                response = self.request("schedule", "08:00", source=source)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(self.record.scheduled_time, time(8))

    def test_early_booking_cannot_be_moved_to_another_day_or_extended(self):
        self.record.scheduled_time = time(8)
        for day, duration in ((date(2099, 1, 6), 60), (self.record.scheduled_date, 90)):
            with self.subTest(day=day, duration=duration):
                with self.assertRaisesRegex(ValueError, "09:00 UK time"):
                    validate_coach_session_start("student-support", day, time(8), duration, existing=self.record)

    def test_other_event_types_and_review_policy_are_preserved(self):
        validate_coach_session_start("first-session", date(2099, 1, 5), time(8), 60)
        for at in (time(9), time(9, 30)):
            validate_review_interval(date(2099, 1, 5), at, 60)
        with self.assertRaises(ValueError):
            validate_review_interval(date(2099, 1, 5), time(8), 60)
        with self.assertRaises(ValueError):
            validate_review_interval(date(2099, 1, 5), time(16, 30), 60)

    def test_lms_introduction_in_shared_schedule_path_keeps_its_hours(self):
        self.record.event_type = views.LMS_INTRODUCTION_EVENT_TYPE
        self.mocks["find_catchup_calendar_record"].return_value = (self.record, "Example Coach")
        response = self.request("schedule", "08:00", source=self.record.event_type)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.record.scheduled_time, time(8))

    def test_create_retry_of_existing_early_booking_does_not_reserve_another(self):
        self.record.scheduled_time = time(8)
        self.manager.filter.return_value.first.return_value = self.record
        with patch.object(views, "booking_request_matches_record", return_value=True):
            response = self.request("book", "08:00")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(json.loads(response.content)["operation"]["replayed"])
        self.mocks["reserve_coach_calendar_booking"].assert_not_called()
        self.mocks["synchronize_reserved_calendar_event"].assert_called_once()
        self.support_availability.assert_not_called()

    @patch("coach_api.views.get_graph_settings", return_value={"timezone": "GMT Standard Time"})
    def test_support_invitation_names_the_actual_scheduler(self, _settings):
        self.record.learner_name = self.learner.username
        self.record.learner_email = self.learner.email
        coach_event = {**self.event, "_bookingInitiator": "coach"}
        coach_payload = views.build_graph_event_payload(self.record, coach_event)
        learner_payload = views.build_graph_event_payload(self.record, self.event)
        self.assertIn("Example Coach has scheduled this session", coach_payload["body"]["content"])
        self.assertNotIn("Example Learner has booked this session", coach_payload["body"]["content"])
        self.assertIn("Example Learner has booked this session", learner_payload["body"]["content"])


class CoachSupportAvailabilityTests(SimpleTestCase):
    def setUp(self):
        holiday_patcher = patch("coach_api.views.england_non_delivery_reason", return_value="")
        holiday_patcher.start()
        self.addCleanup(holiday_patcher.stop)

    @patch("learner_api.coach_availability.coach_session_slot_is_free", return_value=False)
    @patch("coach_api.booking_availability.ensure_coach_calendar_available")
    @patch("coach_api.booking_availability.ensure_coach_outlook_available")
    def test_busy_outlook_slot_says_coach_is_busy(self, outlook_available, local_available, slot_is_free):
        outlook_available.side_effect = views.LearnerCalendarConflict("The coach is busy at that time. Please choose another time.")
        with self.assertRaisesRegex(views.LearnerCalendarConflict, "coach is busy at that time"):
            ensure_coach_support_slot_available("coach@example.invalid", date(2099, 1, 5), time(10), 60)
        slot_is_free.assert_called_once_with(
            "coach@example.invalid", date(2099, 1, 5), time(10), 60,
            record=None, enforce_learner_date_restriction=False,
        )
        local_available.assert_called_once()
        outlook_available.assert_called_once()

    @patch("learner_api.coach_availability.coach_session_slot_is_free", return_value=False)
    @patch("coach_api.booking_availability.ensure_coach_calendar_available")
    @patch("coach_api.booking_availability.ensure_coach_outlook_available")
    def test_busy_lms_slot_says_coach_is_busy_without_second_outlook_read(self, outlook_available, local_available, _slot):
        local_available.side_effect = views.LearnerCalendarConflict("The coach is busy at that time. Please choose another time.")
        with self.assertRaisesRegex(views.LearnerCalendarConflict, "coach is busy at that time"):
            ensure_coach_support_slot_available("coach@example.invalid", date(2099, 1, 5), time(10), 60)
        outlook_available.assert_not_called()

    @patch("learner_api.coach_availability.coach_session_slot_is_free", return_value=False)
    @patch("coach_api.booking_availability.ensure_coach_calendar_available")
    @patch("coach_api.booking_availability.ensure_coach_outlook_available")
    def test_outside_working_slots_is_not_misreported_as_busy(self, _outlook, _local, _slot):
        with self.assertRaisesRegex(views.LearnerCalendarConflict, "available working slots"):
            ensure_coach_support_slot_available("coach@example.invalid", date(2099, 1, 5), time(10), 60)

    @patch("learner_api.coach_availability.coach_session_slot_is_free")
    def test_invalid_interval_is_explained_before_calendar_read(self, slot_is_free):
        with self.assertRaisesRegex(views.LearnerCalendarConflict, "15-minute interval"):
            ensure_coach_support_slot_available("coach@example.invalid", date(2099, 1, 5), time(10, 7), 60)
        slot_is_free.assert_not_called()

    @patch("learner_api.coach_availability.coach_session_slot_is_free")
    def test_unavailable_outlook_check_fails_closed(self, slot_is_free):
        from learner_api.coach_availability import AvailabilityUnavailable
        slot_is_free.side_effect = AvailabilityUnavailable("Graph unavailable")
        with self.assertRaisesRegex(CoachAvailabilityUnavailable, "Outlook calendar.*No changes were saved"):
            ensure_coach_support_slot_available("coach@example.invalid", date(2099, 1, 5), time(10), 60)

    @patch("learner_api.coach_availability.coach_session_slot_is_free", return_value=False)
    @patch("coach_api.booking_availability.ensure_coach_calendar_available")
    @patch("coach_api.booking_availability.ensure_coach_outlook_available")
    def test_second_outlook_read_failure_does_not_claim_coach_is_busy(self, outlook_available, _local, _slot):
        outlook_available.side_effect = CoachAvailabilityUnavailable("Graph unavailable")
        with self.assertRaisesRegex(CoachAvailabilityUnavailable, "Outlook calendar.*No changes were saved"):
            ensure_coach_support_slot_available("coach@example.invalid", date(2099, 1, 5), time(10), 60)


class RecordingRecoveryOccupancyTests(SimpleTestCase):
    def test_placeholder_and_reservation_agree_between_availability_and_confirmation(self):
        from .booking_reservations import occupied_calendar_slots
        for event_type in ("mcr", "progress-review", "catch-up", "student-support", "first-session"):
            record = CoachCalendarEvent(event_type=event_type, status="not-scheduled",
                                        scheduled_date=date(2099, 1, 5), scheduled_time=time(11))
            for reading in (True, False):
                with self.subTest(event_type=event_type, reading=reading):
                    self.assertFalse(occupied_calendar_slots(record, availability_read=reading))
                    record.sync_state = "reconciliation"
                    self.assertTrue(occupied_calendar_slots(record, availability_read=reading))
                    record.sync_state = "pending"

    def setUp(self):
        self.record = CoachCalendarEvent(
            pk=17, event_type="recorded-recovery", status=CoachCalendarEvent.STATUS_SCHEDULED,
            sync_state=CoachCalendarEvent.SYNC_SYNCED, owner_email="coach@example.invalid",
            learner_id=7, learner_email="learner@example.invalid",
            scheduled_date=date(2099, 1, 5), scheduled_time=time(12), duration_minutes=120,
        )
        self.manager_patcher = patch.object(CoachCalendarEvent, "objects")
        manager = self.manager_patcher.start()
        self.addCleanup(self.manager_patcher.stop)
        query = manager.filter.return_value
        query.filter.return_value = query
        query.exclude.return_value = query
        query.only.return_value = [self.record]

    def test_recording_task_frees_coach_but_still_blocks_its_learner(self):
        ensure_coach_calendar_available("coach@example.invalid", date(2099, 1, 5), time(12), 60)
        conflict = views.find_learner_calendar_conflict(
            learner_id=7, learner_email="learner@example.invalid",
            scheduled_date=date(2099, 1, 5), scheduled_time=time(12), duration_minutes=60,
        )
        self.assertIs(conflict, self.record)

    def test_real_session_still_blocks_coach_without_learner_wording(self):
        self.record.event_type = "student-support"
        with self.assertRaisesRegex(views.LearnerCalendarConflict, "The coach is busy at that time"):
            ensure_coach_calendar_available("coach@example.invalid", date(2099, 1, 5), time(12), 60)
