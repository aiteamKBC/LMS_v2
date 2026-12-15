"""Home reporting dates use the same verified owner as hours; no database I/O."""
from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from .home_progress import programme_start


class HomeProgrammeDatesTests(SimpleTestCase):
    def test_canonical_programme_date_wins_over_stale_enrolment(self):
        source = SimpleNamespace(start_date=date(2026, 2, 10))
        with patch('learner_api.home_progress._group_dates', side_effect=AssertionError('Unnecessary fallback')):
            self.assertEqual(programme_start(source, {'start_date': date(2026, 2, 3)}), date(2026, 2, 3))

    def test_iso_canonical_date(self):
        with patch('learner_api.home_progress._group_dates', side_effect=AssertionError('Unnecessary fallback')):
            self.assertEqual(programme_start(SimpleNamespace(), {'start_date': '2026-02-03'}), date(2026, 2, 3))

    def test_missing_canonical_date_retains_existing_cohort_fallback(self):
        source = SimpleNamespace()
        with patch('learner_api.home_progress._group_dates', return_value=(date(2026, 2, 9), None, 'cohort')) as fallback:
            self.assertEqual(programme_start(source, {'start_date': None}), date(2026, 2, 9))
        fallback.assert_called_once_with(source)

    def test_unknown_date_remains_unknown(self):
        with patch('learner_api.home_progress._group_dates', return_value=(None, None, 'learner')):
            self.assertIsNone(programme_start(SimpleNamespace(), {}))
