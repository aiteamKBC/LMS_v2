"""Learner support slots and writes use the same London 09:00 boundary."""
from contextlib import ExitStack
from datetime import date, time
from inspect import unwrap
import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import RequestFactory, SimpleTestCase

from coach_api.models import CoachCalendarEvent
from coach_api import views as coach_views
from . import calendar, coach_availability as availability


class LearnerSlotHoursTests(SimpleTestCase):
    def setUp(self):
        self.owner = "coach@example.invalid"
        self.query = MagicMock()
        self.query.filter.return_value = self.query
        self.query.exclude.return_value = self.query
        self.query.__iter__.side_effect = lambda: iter([])
        self.schedule = {
            "scheduleId": self.owner, "availabilityView": "0" * 96,
            "workingHours": {"startTime": "08:00:00", "endTime": "17:00:00",
                             "daysOfWeek": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"],
                             "timeZone": {"name": "GMT Standard Time"}},
        }
        for patcher in (
            patch("learner_api.booking_calendar.booking_date_restriction", return_value=None),
            patch.object(CoachCalendarEvent.objects, "filter", return_value=self.query),
            patch.object(coach_views, "microsoft_graph_request", return_value={"value": [self.schedule]}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_support_starts_at_nine_in_winter_and_summer(self):
        for day in (date(2099, 1, 5), date(2099, 7, 6)):
            with self.subTest(day=day):
                slots = availability.free_slots(self.owner, day, availability.uk_offset_minutes(day), minimum_start=time(9))
                self.assertEqual(slots[0], "09:00")
                self.assertIn("09:30", slots)
                self.assertNotIn("08:00", slots)
                self.assertEqual(slots[-1], "16:00")

    def test_later_outlook_start_is_preserved_and_other_session_hours_are_unchanged(self):
        day = date(2099, 1, 5)
        self.assertIn("08:00", availability.free_slots(self.owner, day, 0))
        self.schedule["workingHours"]["startTime"] = "09:30:00"
        self.assertEqual(availability.free_slots(self.owner, day, 0, minimum_start=time(9))[0], "09:30")

    def test_start_boundary_is_london_time_even_for_another_outlook_zone(self):
        self.schedule["workingHours"]["timeZone"]["name"] = "UTC"
        slots = availability.free_slots(self.owner, date(2099, 7, 6), -60, minimum_start=time(9))
        self.assertEqual(slots[0], "09:00")

    def test_busy_slots_remain_excluded(self):
        self.schedule["availabilityView"] = "0" * 36 + "2" * 4 + "0" * 56
        slots = availability.free_slots(self.owner, date(2099, 1, 5), 0, minimum_start=time(9))
        self.assertEqual(slots[0], "10:00")

    def test_catchup_keeps_nine_to_five_hours(self):
        slots = availability.free_slots(self.owner, date(2099, 1, 5), 0, uk_working_hours=True)
        self.assertEqual((slots[0], slots[-1]), ("09:00", "16:00"))

    def test_coach_support_can_use_outlook_hours_without_learner_date_range(self):
        day = date(2099, 1, 5)
        with patch("learner_api.booking_calendar.booking_date_restriction", return_value=object()):
            self.assertEqual(availability.free_slots(self.owner, day, 0), [])
            slots = availability.free_slots(self.owner, day, 0, enforce_learner_date_restriction=False)
        self.assertIn("09:00", slots)

    def test_recording_recovery_does_not_hide_coach_slots_but_real_meeting_does(self):
        recovery = CoachCalendarEvent(
            event_type="recorded-recovery", status=CoachCalendarEvent.STATUS_SCHEDULED,
            sync_state=CoachCalendarEvent.SYNC_SYNCED, scheduled_date=date(2099, 1, 5),
            scheduled_time=time(12), duration_minutes=120,
        )
        self.query.__iter__.side_effect = lambda: iter([recovery])
        slots = availability.free_slots(self.owner, date(2099, 1, 5), 0)
        self.assertIn("12:00", slots)

        recovery.event_type = "student-support"
        slots = availability.free_slots(self.owner, date(2099, 1, 5), 0)
        self.assertNotIn("12:00", slots)
        self.assertIn("14:00", slots)

    def test_availability_endpoint_applies_support_rule_to_both_learner_kinds(self):
        model = MagicMock()
        model.all_learners.filter.return_value.defer.return_value = model.all_learners.filter.return_value
        model.all_learners.filter.return_value.first.return_value = SimpleNamespace(coach_email=self.owner)
        for kind in ("commercial", "apprenticeship"):
            for session_type, first_time in (("student-support", "09:00"), ("other", "08:00")):
                with self.subTest(kind=kind, session_type=session_type):
                    request = RequestFactory().get("/slots", {"date": "2099-01-05", "purpose": "coach-session",
                                                              "sessionType": session_type, "timezoneOffsetMinutes": -120})
                    with patch.dict("learner_api.learner_detail.SOURCE_MODELS", {kind: model}), \
                            patch("learner_api.identity.learner_profile_for_source", return_value=SimpleNamespace(coach_email=self.owner)):
                        response = unwrap(availability.coach_available_slots)(request, kind, 7)
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(json.loads(response.content)["times"][0], first_time)


class LearnerBookingHoursTests(SimpleTestCase):
    def test_new_support_booking_rejects_early_time_before_reserving_or_contacting_graph(self):
        for kind in ("commercial", "apprenticeship"):
            for start in ("08:00", "08:59", "09:00", "09:30"):
                with self.subTest(kind=kind, start=start), ExitStack() as stack:
                    learner = SimpleNamespace(id=7, username="Example Learner", email="learner@example.invalid",
                                              coach_email="coach@example.invalid", coach_name="Example Coach")
                    model = MagicMock()
                    model.all_learners.filter.return_value.defer.return_value = model.all_learners.filter.return_value
                    model.all_learners.filter.return_value.first.return_value = learner
                    stack.enter_context(patch.dict(calendar.SOURCE_MODELS, {kind: model}))
                    stack.enter_context(patch.object(calendar, "_calendar_profile", return_value=learner))
                    stack.enter_context(patch.object(calendar, "source_for_learner", return_value=SimpleNamespace(kind="curriculum")))
                    stack.enter_context(patch.object(calendar, "booking_date_restriction", return_value=None))
                    records = stack.enter_context(patch.object(CoachCalendarEvent.objects, "filter"))
                    records.return_value.first.return_value = None
                    record = CoachCalendarEvent(pk=1, event_key="example", event_type="student-support")
                    reserve = stack.enter_context(patch.object(coach_views, "reserve_coach_calendar_booking", return_value=(record, True)))
                    sync = stack.enter_context(patch.object(coach_views, "synchronize_reserved_calendar_event", return_value=(record, "", True)))
                    stack.enter_context(patch.object(coach_views, "build_booked_calendar_event", return_value={}))
                    stack.enter_context(patch.object(calendar, "_serialize_event", return_value={"eventKey": "example"}))
                    free = stack.enter_context(patch.object(availability, "coach_session_slot_is_free", return_value=True))
                    stack.enter_context(patch("learner_api.calendar_connections.booking_conflicts", return_value=False))
                    request = RequestFactory().post("/book", json.dumps({"sessionType": "student-support",
                        "scheduledDate": "2099-01-05", "scheduledTime": start, "durationMinutes": 60,
                        "timezoneOffsetMinutes": -120}), content_type="application/json")
                    response = unwrap(calendar.learner_calendar_book)(request, kind, 7)
                    self.assertEqual(response.status_code, 400 if start < "09:00" else 201, response.content)
                    if start < "09:00":
                        self.assertIn("09:00 UK", json.loads(response.content)["error"])
                        reserve.assert_not_called()
                        sync.assert_not_called()
                        free.assert_not_called()
                    else:
                        reserve.assert_called_once()
                        sync.assert_called_once()

    def test_support_reschedule_rejects_early_time_without_saving(self):
        record = CoachCalendarEvent(pk=1, event_key="example", event_type="student-support", status="scheduled",
                                    scheduled_date=date(2099, 1, 5), scheduled_time=time(10), duration_minutes=60)
        for kind in ("commercial", "apprenticeship"):
            with self.subTest(kind=kind), patch.object(calendar, "_learner_booking_record", return_value=record), \
                    patch.object(calendar, "booking_date_restriction", return_value=None), \
                    patch.object(coach_views, "persist_calendar_sync_reservation") as save, \
                    patch.object(availability, "coach_session_slot_is_free") as free:
                request = RequestFactory().post("/reschedule", json.dumps({"eventKey": "example",
                    "scheduledDate": "2099-01-05", "scheduledTime": "08:00", "durationMinutes": 60}),
                    content_type="application/json")
                response = unwrap(calendar.learner_calendar_reschedule)(request, kind, 7)
                self.assertEqual(response.status_code, 400, response.content)
                save.assert_not_called()
                free.assert_not_called()

    def test_existing_unchanged_support_slot_can_retry_but_pending_slot_cannot(self):
        record = CoachCalendarEvent(event_type="student-support", status="scheduled",
                                    scheduled_date=date(2099, 1, 5), scheduled_time=time(8), duration_minutes=60)
        with patch.object(availability, "coach_session_slot_is_free", return_value=True) as free:
            self.assertIsNone(calendar._coach_session_time_error("coach@example.invalid", record.scheduled_date,
                              record.scheduled_time, 60, record=record))
            free.assert_called_once()
            record.status = "not-scheduled"
            response = calendar._coach_session_time_error("coach@example.invalid", record.scheduled_date,
                        record.scheduled_time, 60, record=record)
        self.assertEqual(response.status_code, 400)

    def test_other_session_types_keep_their_existing_rule(self):
        with patch.object(availability, "coach_session_slot_is_free", return_value=True) as free:
            self.assertIsNone(calendar._coach_session_time_error("coach@example.invalid", date(2099, 1, 5),
                              time(8), 60, session_type="gateway"))
            free.assert_called_once()
