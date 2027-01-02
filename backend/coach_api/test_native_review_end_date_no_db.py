"""Calendar coverage for the learner's own recurring review end date."""

from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from curriculum_api.review_management.application import learner_occurrences as review_instances
from curriculum_api.review_management.domain.occurrence_identity import review_calendar_event_key, reconcile_review_event_keys
from curriculum_api.review_management.infrastructure import template_rows
from learner_api import calendar
from . import views
from .models import CoachCalendarEvent


class NativeReviewEndDateTests(SimpleTestCase):
    def setUp(self):
        self.source = SimpleNamespace(
            pk=17, start_date="2026-01-01", end_date="2027-06-30",
            learner_start_date="2026-01-01", learner_end_date="2028-01-28",
        )
        self.profile = SimpleNamespace(
            id=42, enrolment_id=17, programme_id="programme", programme="Programme",
            programme_status="Active", cohort="Cohort", username="Synthetic Learner",
            email="learner@example.test", coach_name="", coach_email="",
        )
        self.gateway_template = {
            "id": "gateway_review", "review_type_id": "gateway_review", "enabled": True,
            "recurrence_interval": 27, "recurrence_unit": "months", "applicable_statuses": ["Active"],
        }
        templates = [
            {"id": code, "review_type_id": code, "enabled": True,
             "recurrence_interval": interval, "recurrence_unit": "months"}
            for code, interval in (("mcm", 1), ("progress_review", 3), ("custom", 1))
        ] + [self.gateway_template]
        self.manual = self.enterContext(patch.object(
            review_instances, "resolve_learner_manual_occurrences", return_value=[],
        ))
        self.enterContext(patch.object(review_instances, "list_enabled_review_templates", return_value=templates))
        self.overrides = self.enterContext(patch.object(
            review_instances, "_fetch_learner_scoped_overrides_for_reviews", return_value={},
        ))
        self.enterContext(patch.object(
            review_instances, "review_type_index",
            return_value={template["id"]: {"code": template["id"]} for template in templates},
        ))
        self.enterContext(patch.object(views, "resolve_curriculum_programme_id", return_value="programme"))
        self.identity = self.enterContext(patch.object(views, "resolve_effective_aptem_ids", return_value=({}, set())))
        self.imported_events = self.enterContext(patch.object(views, "fetch_aptem_review_events", return_value=([], set())))

    def learner_events(self, **options):
        return calendar._generated_cycle_events(self.source, self.profile, set(), **options)

    def coach_events(self, **options):
        return views.resolve_coach_review_events(
            "coach@example.test", "Coach", [self.profile],
            source_schedule_rows=({42: self.source}, {}), **options,
        )["events"]

    def test_extension_is_shared_by_both_calendars_for_mcm_and_progress_reviews(self):
        for events in (self.learner_events(), self.coach_events()):
            mcm = [event for event in events if event["source"] == "mcr"]
            progress = [event for event in events if event["source"] == "progress-review"]
            self.assertEqual((len(mcm), mcm[-1]["targetDate"]), (24, "2028-01-01"))
            self.assertEqual(mcm[-1]["eventKey"], review_calendar_event_key(42, "mcm", 24))
            self.assertEqual(mcm[-1]["status"], CoachCalendarEvent.STATUS_NOT_SCHEDULED)
            self.assertEqual((len(progress), progress[-1]["targetDate"]), (8, "2028-01-01"))
            self.assertEqual(progress[-1]["eventKey"], review_calendar_event_key(42, "progress_review", 8))
            self.assertEqual(progress[-1]["status"], CoachCalendarEvent.STATUS_NOT_SCHEDULED)
            custom = [event for event in events if event["reviewTypeCode"] == "custom"]
            # dev uses personal bounds for every native template and manual review.
            self.assertEqual((len(custom), custom[-1]["targetDate"]), (24, "2028-01-01"))
        self.assertEqual(self.manual.call_args.kwargs["window_end"], date(2028, 1, 28))

    def test_learner_month_and_coach_query_windows_limit_both_review_types(self):
        january = self.learner_events(month="2028-01")
        self.assertEqual([(event["source"], event["targetDate"]) for event in january],
                         [("mcr", "2028-01-01"), ("progress-review", "2028-01-01"), ("review", "2028-01-01"), ("review", "2028-01-28")])
        self.assertEqual(self.learner_events(month="2028-02"), [])
        july = self.coach_events(end_date=date(2027, 7, 1))
        self.assertEqual([event["source"] for event in july if event["targetDate"] == "2027-07-01"],
                         ["mcr", "progress-review", "review"])

    def test_shorter_learner_end_and_missing_or_invalid_learner_end(self):
        for learner_end, mcm_end, progress_end in (
            ("2027-03-15", "2027-03-01", "2027-01-01"),
            (None, "2027-06-01", "2027-04-01"),
        ):
            with self.subTest(learner_end=learner_end):
                self.source.learner_end_date = learner_end
                for events in (self.learner_events(), self.coach_events()):
                    mcm_dates = [event["targetDate"] for event in events if event["source"] == "mcr"]
                    progress_dates = [event["targetDate"] for event in events if event["source"] == "progress-review"]
                    self.assertEqual((mcm_dates[-1], progress_dates[-1]), (mcm_end, progress_end))

    def test_invalid_personal_end_keeps_dev_fail_closed_dates(self):
        self.source.learner_end_date = "invalid"
        self.assertEqual(self.learner_events(), [])
        self.assertEqual(self.coach_events(), [])

    def test_shorter_learner_end_keeps_a_saved_learner_appointment(self):
        self.source.learner_end_date = "2027-03-15"
        event_key = review_calendar_event_key(42, "progress_review", 5)
        booking = CoachCalendarEvent(
            event_key=event_key, event_type="progress-review", review_template_id="progress_review", learner_id=42,
            sequence=5, target_date=date(2027, 4, 1), scheduled_date=date(2027, 4, 3),
            status=CoachCalendarEvent.STATUS_SCHEDULED,
        )
        saved_event = {"eventKey": event_key, "source": "progress-review", "status": booking.status, "date": "2027-04-03"}
        with patch.object(calendar, "_serialize_event", return_value=saved_event), \
             patch.object(template_rows, "get_review_template_rows", return_value=[]), \
             patch.object(calendar, "review_type_rows_by_template", return_value={}):
            events = calendar._curriculum_cycle_events(self.source, self.profile, [booking])
        self.assertIn(saved_event, events)
        self.assertFalse(any(event["source"] == "progress-review" and event.get("targetDate") == "2027-04-01" for event in events))

    def test_aptem_reviews_keep_their_imported_dates(self):
        self.source.aptem_id = "700"
        self.identity.return_value = ({42: 700}, set())
        imported = [
            {"source": "mcr", "reviewSource": "aptem", "targetDate": "2027-06-01"},
            {"source": "progress-review", "reviewSource": "aptem", "targetDate": "2027-04-01"},
        ]
        self.imported_events.return_value = (imported, {42})
        self.assertEqual(self.learner_events(), [])
        self.assertEqual(self.coach_events(), imported)

    def test_gateway_uses_milestone_then_learner_end_with_the_same_booking_key(self):
        gateway_key = review_calendar_event_key(42, "gateway_review", 1)
        for gateway_date, expected in ((date(2027, 4, 1), "2027-04-01"), (None, "2028-01-28")):
            with self.subTest(gateway_date=gateway_date):
                self.profile.gateway_review_date = gateway_date
                for events in (self.learner_events(), self.coach_events()):
                    gateway = [event for event in events if event["reviewTypeCode"] == "gateway_review"]
                    self.assertEqual(len(gateway), 1)
                    self.assertEqual(gateway[0]["targetDate"], expected)
                    self.assertEqual(gateway[0]["eventKey"], gateway_key)
                    self.assertEqual(gateway[0]["source"], "review")
                    self.assertEqual(gateway[0]["status"], CoachCalendarEvent.STATUS_NOT_SCHEDULED)

    def test_gateway_milestone_takes_priority_even_when_the_template_date_fits(self):
        self.gateway_template["recurrence_interval"] = 18
        self.profile.gateway_review_date = date(2027, 8, 1)
        august = self.learner_events(month="2027-08")
        self.assertIn("gateway_review", [event["reviewTypeCode"] for event in august])
        self.assertNotIn("gateway_review", [event["reviewTypeCode"] for event in self.learner_events(month="2027-07")])
        self.assertNotIn("gateway_review", [
            event["reviewTypeCode"] for event in self.coach_events(end_date=date(2027, 7, 31))
        ])
        for events in (self.learner_events(), self.coach_events()):
            gateway = [event["targetDate"] for event in events if event["reviewTypeCode"] == "gateway_review"]
            self.assertEqual(gateway, ["2027-08-01"])

    def test_gateway_uses_only_the_first_template_date_when_no_milestone_is_set(self):
        self.gateway_template["recurrence_unit"] = "weeks"
        for interval in (26, 27):
            with self.subTest(interval=interval):
                self.gateway_template["recurrence_interval"] = interval
                expected = "2026-07-02" if interval == 26 else "2026-07-09"
                for events in (self.learner_events(), self.coach_events()):
                    gateway = [event["targetDate"] for event in events if event["reviewTypeCode"] == "gateway_review"]
                    self.assertEqual(gateway, [expected])
                self.assertNotIn("gateway_review", [
                    event["reviewTypeCode"] for event in self.learner_events(month="2027-01")
                ])

    def test_gateway_does_not_revive_a_skipped_or_ineligible_review(self):
        self.profile.gateway_review_date = date(2027, 4, 1)
        for skipped in ("2028-04-01", "2027-04-01"):
            self.overrides.return_value = {"gateway_review": {skipped: {"action": "skip"}}}
            self.assertNotIn("gateway_review", [event["reviewTypeCode"] for event in self.learner_events()])
        self.overrides.return_value = {}
        self.profile.programme_status = "Withdrawn"
        self.assertNotIn("gateway_review", [event["reviewTypeCode"] for event in self.learner_events()])
        self.profile.programme_status = "Active"
        self.profile.gateway_review_date = None
        self.source.learner_end_date = None
        self.assertNotIn("gateway_review", [event["reviewTypeCode"] for event in self.learner_events()])

    def test_gateway_target_change_keeps_the_saved_appointment_on_the_same_review(self):
        self.profile.gateway_review_date = date(2027, 4, 1)
        event_key = review_calendar_event_key(42, "gateway_review", 1)
        booking = CoachCalendarEvent(
            event_key=event_key, event_type="review", review_template_id="gateway_review", learner_id=42,
            sequence=1, target_date=date(2027, 4, 1), scheduled_date=date(2027, 4, 9),
            status=CoachCalendarEvent.STATUS_SCHEDULED, meeting_link="https://example.test/meeting",
        )
        self.profile.gateway_review_date = date(2027, 3, 1)
        coach_events = self.coach_events()
        matches = reconcile_review_event_keys(coach_events, [booking])
        self.assertIs(matches[event_key], booking)
        scheduled = {
            "eventKey": event_key, "status": booking.status,
            "date": booking.scheduled_date.isoformat(), "meetingLink": booking.meeting_link,
        }
        with patch.object(calendar, "_serialize_event", return_value=scheduled):
            learner_events = calendar._curriculum_cycle_events(self.source, self.profile, [booking])
        matching = [event for event in learner_events if event["eventKey"] == event_key]
        self.assertEqual(len(matching), 1)
        self.assertEqual({key: matching[0][key] for key in scheduled}, scheduled)
        self.assertEqual(matching[0]["reviewTemplateId"], "gateway_review")
