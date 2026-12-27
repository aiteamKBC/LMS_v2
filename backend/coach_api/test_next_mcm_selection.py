import json
from contextlib import nullcontext
from datetime import date, time
from inspect import unwrap
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from django.test import RequestFactory

from . import next_mcm_selection as selection, views


class NextMcmSelectionTests(TestCase):
    owner = "coach@example.invalid"
    current_key = "imported-review:current"
    next_key = "imported-review:next"

    def setUp(self):
        self.current = self.overlay(self.current_key)
        self.successor = self.overlay(self.next_key)
        self.definitions = {
            self.current_key: self.definition(self.current_key, "101"),
            self.next_key: self.definition(self.next_key, "102"),
        }
        self.enterContext(patch.object(views, "_imported_review_definition", side_effect=self.load_definition))
        self.find_overlay = self.enterContext(
            patch.object(views, "_owned_migrated_overlay", side_effect=self.owned_overlay)
        )
        self.enterContext(patch.object(views, "lock_learner_calendar"))
        self.enterContext(patch.object(selection, "_locked_overlay", return_value=self.current))
        self.enterContext(patch.object(selection.transaction, "atomic", side_effect=nullcontext))
        self.booking = self.enterContext(patch.object(selection, "booking_for_overlay", return_value=SimpleNamespace(
            event_type="mcr", status="scheduled", sync_state="synced", scheduled_date=date(2027, 1, 28),
            scheduled_time=time(9),
        )))

    def overlay(self, key):
        return SimpleNamespace(event_key=key, status="in-progress", meeting_intelligence={"existingMetadata": True}, save=Mock())

    def definition(self, key, source_id):
        return {
            "migratedForm": True,
            "instance": {"id": key, "learnerId": 1},
            "historicalReview": {"id": source_id, "type": "Monthly Coaching Meeting"},
        }

    def load_definition(self, owner, review_id, *, pdf_only):
        self.assertEqual(owner, self.owner)
        self.assertTrue(pdf_only)
        return self.definitions.get(review_id)

    def owned_overlay(self, owner, definition):
        return self.current if definition["instance"]["id"] == self.current_key else self.successor

    def save(self, expected=None):
        request = RequestFactory().post("/next-mcm", {"reviewKey": self.next_key, "expectedReviewKey": expected},
                                        content_type="application/json")
        request.coach_email = self.owner
        return unwrap(selection.next_mcm_selection)(request, self.current_key)

    def load(self):
        request = RequestFactory().get("/next-mcm")
        request.coach_email = self.owner
        return unwrap(selection.next_mcm_selection)(request, self.current_key)

    def test_reads_empty_selection_for_all_imported_mcm_types(self):
        for review_type in ("Monthly Coaching Meeting", "Monthly Coaching", "MCM"):
            with self.subTest(review_type=review_type):
                self.definitions[self.current_key]["historicalReview"]["type"] = review_type
                response = self.load()
                self.assertEqual(response.status_code, 200)
                self.assertEqual(json.loads(response.content), {"reviewKey": None})

    def test_refuses_non_mcm_and_missing_owned_overlay(self):
        review = self.definitions[self.current_key]["historicalReview"]
        review["type"] = "Progress Review"
        self.assertEqual(self.load().status_code, 404)
        self.find_overlay.assert_not_called()
        review["type"] = "MCM"
        self.find_overlay.side_effect = None
        self.find_overlay.return_value = None
        self.assertEqual(self.load().status_code, 404)

    def test_refuses_to_edit_a_completed_current_review(self):
        self.current.status = "completed"
        self.assertEqual(self.save().status_code, 409)
        self.current.save.assert_not_called()

    def test_saves_an_earlier_planned_review_appointment_without_touching_answers(self):
        self.definitions[self.current_key]["instance"]["targetDate"] = "2027-01-15"
        self.definitions[self.next_key]["instance"]["targetDate"] = "2026-12-15"
        self.assertEqual(self.save().status_code, 200)
        self.assertEqual(self.current.meeting_intelligence, {"existingMetadata": True, selection.STATE_KEY: self.next_key})
        self.current.save.assert_called_once_with(update_fields=["meeting_intelligence"])

        response = self.load()
        self.assertEqual(json.loads(response.content), {"reviewKey": self.next_key})
        self.assertEqual(self.save().status_code, 200)
        self.current.save.assert_called_once()

    def test_refuses_unbooked_or_unrelated_review_and_preserves_previous_choice(self):
        self.current.meeting_intelligence[selection.STATE_KEY] = "imported-review:previous"
        self.assertEqual(self.save().status_code, 409)
        self.booking.return_value = None
        self.assertEqual(self.save(expected="imported-review:previous").status_code, 409)
        self.definitions[self.next_key]["instance"]["learnerId"] = 2
        self.assertEqual(self.save(expected="imported-review:previous").status_code, 404)
        self.assertEqual(self.current.meeting_intelligence[selection.STATE_KEY], "imported-review:previous")
        self.current.save.assert_not_called()

