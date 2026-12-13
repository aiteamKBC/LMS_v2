"""The one corrected MCM stays Planned without changing other imported reviews."""

from types import SimpleNamespace

from django.test import SimpleTestCase

from .review_sources import _corrected_empty_mcm, apply_imported_state


class CorrectedEmptyMcmTests(SimpleTestCase):
    def setUp(self):
        self.event_key = "imported-review:synthetic"
        self.event = {
            "learnerId": "42", "reviewId": "92", "eventKey": self.event_key,
            "source": "mcr", "sourceStatus": "scheduled", "status": "scheduled",
            "ownerEmail": "coach@example.invalid", "ownerName": "Example Coach",
        }
        self.overlay = SimpleNamespace(
            learner_id=42, source_review_id=92, event_key=self.event_key,
            owner_email="coach@example.invalid", status="not-scheduled",
            completed_at=None, _has_lms_form=True, _has_lms_completion_history=False,
            _corrected_planned=True,
        )

    def test_only_the_exact_unbooked_empty_review_matches(self):
        self.assertTrue(_corrected_empty_mcm(self.event, self.overlay, None))
        self.assertFalse(_corrected_empty_mcm({**self.event, "reviewId": "93"}, self.overlay, None))
        self.assertFalse(_corrected_empty_mcm(self.event, self.overlay, object()))
        self.overlay._corrected_planned = False
        self.assertFalse(_corrected_empty_mcm(self.event, self.overlay, None))
        self.overlay._corrected_planned = True
        self.overlay.status = "in-progress"
        self.assertFalse(_corrected_empty_mcm(self.event, self.overlay, None))

    def test_planned_local_correction_survives_scheduled_source_refresh(self):
        result = apply_imported_state(self.event, None, self.overlay, compact=True)
        self.assertEqual(result["status"], "not-scheduled")
        self.assertEqual(result["sourceStatus"], "scheduled")
        self.assertTrue(result["hasReviewForm"])
        self.assertEqual(result["formEventKey"], self.event_key)

    def test_a_completed_source_is_never_demoted(self):
        completed = {**self.event, "sourceStatus": "completed", "status": "completed"}
        result = apply_imported_state(completed, None, self.overlay, compact=True)
        self.assertEqual(result["status"], "completed")
