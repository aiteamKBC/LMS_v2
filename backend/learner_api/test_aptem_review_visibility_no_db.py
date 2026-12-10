"""Modern Aptem visibility decisions without database or external requests."""

from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from coach_api import views
from .aptem_review_visibility import ABSENT, CURRENT, UNKNOWN, modern_review_state


def source_row(index, *, current=True, complete=True, verified=True, classic=False,
               learner_id="700", modern_learner_id="700", modern_review_id=None,
               completed=False):
    review_id = f"synthetic-{index}"
    planned = date(2026, 8, 1) + timedelta(days=index)
    return {
        "learner_id": 42, "id": index, "aptem_review_id": review_id,
        "review_name": f"Monthly Coaching Meeting {index}",
        "review_type": "Monthly Coaching Meeting", "reviewer_name": "Synthetic Coach",
        "learner_name": "Synthetic Learner", "planned_scheduled_date": planned,
        "completed_date": planned if completed else None,
        "status": "Completed" if completed else "Not Scheduled",
        "review_data": {
            "aptem_learner_id": learner_id,
            "aptem_visibility": {"visible": classic, "verified": True},
            "aptem_modern": {
                "aptem_review_id": modern_review_id or review_id,
                "aptem_learner_id": modern_learner_id,
                "verified": verified, "both_tabs_complete": complete,
                "current": current,
            },
        },
        "extraction_status": "complete", "last_error": None,
        "has_review_sections": False, "source_learner_id": learner_id,
    }


class _Cursor:
    def __init__(self, rows):
        self.rows = rows
        self.description = [(key,) for key in rows[0]]

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def execute(self, _sql, _params):
        pass

    def fetchall(self):
        return [tuple(row.values()) for row in self.rows]


class AptemReviewVisibilityTests(SimpleTestCase):
    def test_complete_identity_matched_modern_check_overrides_classic(self):
        self.assertEqual(modern_review_state(source_row(1, current=True, classic=False)), CURRENT)
        self.assertEqual(modern_review_state(source_row(2, current=False, classic=True)), ABSENT)

    def test_incomplete_or_mismatched_checks_remain_unknown(self):
        cases = [
            source_row(1, complete=False, current=False),
            source_row(2, verified=False, current=False),
            source_row(3, modern_learner_id="another-learner", current=False),
            source_row(4, modern_review_id="another-review", current=False),
            source_row(5, learner_id="", modern_learner_id="", current=False),
            source_row(6, current=None),
        ]
        cases.append({**source_row(7), "review_data": {"aptem_visibility": {"visible": False}}})
        for row in cases:
            with self.subTest(review_id=row["id"]):
                self.assertEqual(modern_review_state(row), UNKNOWN)

    def test_current_calendar_counts_exclude_only_confirmed_absent(self):
        profile = SimpleNamespace(id=42, username="Synthetic Learner", email="learner@example.test")
        for total, present in ((27, 16), (28, 15)):
            with self.subTest(total=total, present=present):
                rows = [source_row(index, current=index <= present,
                                   completed=index <= 6)
                        for index in range(1, total + 1)]
                rows.append(source_row(total + 1, current=False, complete=False))
                cursor = _Cursor(rows)
                with patch.object(views, "connections", {"default": SimpleNamespace(cursor=lambda: cursor)}), \
                        patch.object(views, "get_learner_db_alias", return_value="default"), \
                        patch("coach_api.review_sources.imported_learner_identity", return_value={}):
                    events, profiles = views.fetch_aptem_review_events(
                        [profile], {42: 700}, owner_email="coach@example.test",
                        owner_name="Synthetic Coach",
                    )
                self.assertEqual(profiles, {42})
                self.assertEqual(len(events), present + 1)
                self.assertEqual(sum(event["status"] == "completed" for event in events), 6)
                self.assertNotIn(f"imported-review:synthetic-{present + 1}",
                                 {event["eventKey"] for event in events})
