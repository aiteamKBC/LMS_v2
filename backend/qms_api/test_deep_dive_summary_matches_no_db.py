"""Deep Dive summary learner matching, without a database (synthetic data only)."""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from .views import _directory_rows_for_records


def _record(record_id, full_name, lms_learner_id=None):
    return SimpleNamespace(id=record_id, full_name=full_name, lms_learner_id=lms_learner_id)


def _learner(learner_id, username):
    return SimpleNamespace(id=learner_id, username=username)


class DeepDiveSummaryLearnerMatchTests(SimpleTestCase):
    def _run(self, records, by_id, by_name):
        queryset = MagicMock()
        queryset.filter.return_value = by_id
        queryset.annotate.return_value.filter.return_value = by_name
        with patch("learner_api.directory.learner_directory_queryset", return_value=queryset), \
             patch("learner_api.mappers.to_list_row", side_effect=lambda learner: {"id": str(learner.id), "name": learner.username}):
            return _directory_rows_for_records(records), queryset

    def test_matches_by_lms_id_then_exact_name_with_the_later_namesake_winning(self):
        records = [
            _record(1, "Linked Learner", 42),
            _record(2, "  workbook learner "),
            _record(3, "Missing Link", 99),
            _record(4, "Nobody Matches"),
        ]
        matched, queryset = self._run(
            records,
            by_id=[_learner(42, "Linked Learner")],
            by_name=[_learner(7, "Workbook Learner"), _learner(8, "Workbook Learner"), _learner(9, "Missing Link")],
        )

        self.assertEqual(matched["1"], {"id": "42", "name": "Linked Learner"})
        self.assertEqual(matched["2"], {"id": "8", "name": "Workbook Learner"})
        # An LMS id the directory no longer has falls back to the name, as the page did.
        self.assertEqual(matched["3"], {"id": "9", "name": "Missing Link"})
        self.assertNotIn("4", matched)
        queryset.filter.assert_called_once_with(id__in={42, 99})
        names = queryset.annotate.return_value.filter.call_args.kwargs["_deep_dive_name__in"]
        self.assertEqual(names, {"workbook learner", "missing link", "nobody matches"})

    def test_reads_nothing_when_there_are_no_records(self):
        matched, queryset = self._run([], by_id=[], by_name=[])
        self.assertEqual(matched, {})
        queryset.filter.assert_not_called()
        queryset.annotate.assert_not_called()
