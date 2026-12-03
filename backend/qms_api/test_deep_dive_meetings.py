from django.test import SimpleTestCase

from .views import _merge_review_calendar


class DeepDiveMeetingMergeTests(SimpleTestCase):
    def test_linked_lms_booking_replaces_its_aptem_slot(self):
        operational = {
            "mcm": {"last": "old", "next": "2026-12-04", "lastCompleted": "done", "dates": [
                {"number": 1, "date": "2026-11-04", "status": "Not Scheduled"},
                {"number": 2, "date": "2026-12-04", "status": "Not Scheduled"},
            ]},
            "pr": {"last": "", "next": "", "lastCompleted": "", "dates": []},
        }
        events = [
            {"source": "mcr", "reviewSource": "aptem", "sequence": 1,
             "date": "2026-11-04", "status": "not-scheduled"},
            {"source": "mcr", "reviewSource": "aptem", "sequence": 2,
             "calendarEventKey": "linked-booking", "date": "2026-12-09", "status": "scheduled"},
        ]

        merged = _merge_review_calendar(operational, events)

        self.assertEqual(merged["mcm"]["dates"], [
            {"number": 1, "date": "2026-11-04", "status": "Not Scheduled"},
            {"number": 2, "date": "2026-12-09", "status": "Scheduled"},
        ])
        self.assertEqual(merged["mcm"]["next"], "2026-12-09")
        self.assertEqual(merged["pr"], operational["pr"])

    def test_separate_lms_booking_is_added_without_replacing_aptem(self):
        operational = {"pr": {"last": "", "next": "", "lastCompleted": "", "dates": [
            {"number": 1, "date": "2026-11-10", "status": "Not Scheduled"},
        ]}}
        events = [{"source": "progress-review", "reviewSource": "unlinked-booking",
                   "calendarEventKey": "separate-booking", "sequence": 1,
                   "date": "2026-11-17", "status": "scheduled"}]

        merged = _merge_review_calendar(operational, events)

        self.assertEqual(merged["pr"]["dates"], [
            {"number": 1, "date": "2026-11-10", "status": "Not Scheduled"},
            {"number": 2, "date": "2026-11-17", "status": "Scheduled"},
        ])

    def test_native_lms_review_appears_without_aptem_plan(self):
        events = [{"source": "mcr", "sequence": 3, "date": "2026-12-12",
                   "status": "not-scheduled"}]

        merged = _merge_review_calendar({}, events)

        self.assertEqual(merged["mcm"]["dates"], [
            {"number": 3, "date": "2026-12-12", "status": "Not Scheduled"},
        ])
