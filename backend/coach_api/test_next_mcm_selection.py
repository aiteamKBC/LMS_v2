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
        self.enterContext(patch.object(selection, "_coach_review", side_effect=self.coach_review))
        self.enterContext(patch.object(views, "_owned_migrated_overlay", side_effect=self.owned_overlay))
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
        return {"instance": {"id": key, "learnerId": 1}, "historicalReview": {"id": source_id},
                "template": {"reviewTypeCode": "aptem_mcm"}, "readOnly": False}

    def coach_review(self, request, review_id, *, pdf_only):
        return self.owner, self.definitions.get(review_id)

    def owned_overlay(self, owner, definition):
        return self.current if definition["instance"]["id"] == self.current_key else self.successor

    def save(self, expected=None):
        request = RequestFactory().post("/next-mcm", {"reviewKey": self.next_key, "expectedReviewKey": expected},
                                        content_type="application/json")
        return unwrap(selection.next_mcm_selection)(request, self.current_key)

    def test_saves_durable_appointment_identity_without_touching_answers(self):
        self.assertEqual(self.save().status_code, 200)
        self.assertEqual(self.current.meeting_intelligence, {"existingMetadata": True, selection.STATE_KEY: self.next_key})
        self.current.save.assert_called_once_with(update_fields=["meeting_intelligence"])

        response = unwrap(selection.next_mcm_selection)(RequestFactory().get("/next-mcm"), self.current_key)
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

