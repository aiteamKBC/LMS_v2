"""Synthetic accepted-time and catalogue partition regressions, no database."""
from unittest.mock import MagicMock, patch
from types import SimpleNamespace
from django.test import SimpleTestCase
from old_otjh.service import ServiceError
from .free_courses_view import _course_hour_records
from .home_free_courses import actual_hours, combined_seconds, combined_seconds_by_course, training_modules


def record(pk, seconds, **extra):
    return dict(id=pk, accepted=True, actual_seconds=seconds,
                free_course_ref='free-a', free_component_ref=f'component-{pk}', **extra)


class HomeFreeCoursesTests(SimpleTestCase):
    def test_card_ledger_read_validates_owner_and_reads_each_learner_separately(self):
        for learner_id, enrolment_id in ((77, 19), (78, 20)):
            owner = {'id': learner_id, 'enrolment_id': enrolment_id}
            with patch('learner_api.canonical_learning.require_profile', return_value=owner) as resolve, \
                 patch('learner_api.canonical_learning.entries_for', return_value=[]) as entries:
                self.assertEqual(_course_hour_records(SimpleNamespace(pk=learner_id, enrolment_id=enrolment_id)), [])
            resolve.assert_called_once_with(enrolment_id)
            entries.assert_called_once_with(owner, monthly_summary=True)

    def test_card_ledger_read_rejects_mismatched_owner_before_reading_hours(self):
        with patch('learner_api.canonical_learning.require_profile', return_value={'id': 78}), \
             patch('learner_api.canonical_learning.entries_for') as entries:
            with self.assertRaises(ServiceError):
                _course_hour_records(SimpleNamespace(pk=77, enrolment_id=19))
        entries.assert_not_called()

    def test_course_totals_partition_home_without_duplicating_sessions_or_native_awards(self):
        first = record(1, 400)
        second = {**record(2, 369), 'free_component_ref': 'component-1'}
        other = {**record(3, 200), 'free_course_ref': 'free-b'}
        unknown = {**record(4, 100), 'free_course_ref': None}
        records = [first, dict(first), second, other, unknown]
        native = {('free-a', 'component-1'): 3600, ('free-b', 'new'): 1800}
        totals = combined_seconds_by_course(records, native)
        self.assertEqual(totals, {'free-a': 769, 'free-b': 2000, None: 100})
        self.assertEqual(sum(totals.values()), combined_seconds(records, native))

    def test_historical_seconds_and_distinct_native_awards_are_added(self):
        self.assertEqual(combined_seconds([record(1, 400), record(2, 369)],
                                         {('free-a', 'other'): 3600}), 4369)

    def test_recorded_time_wins_over_authored_award_for_same_activity(self):
        entry = record(1, 400)
        self.assertEqual(combined_seconds([entry, dict(entry)],
                                         {('free-a', 'component-1'): 3600}), 400)

    def test_nonaccepted_and_programme_seconds_are_not_free_hours(self):
        rejected = {**record(1, 400), 'accepted': False}
        self.assertEqual(combined_seconds([rejected, {'id': 3, 'accepted': True,
                                                     'actual_seconds': 800}], {}), 0)

    def test_separate_sessions_keep_recorded_time(self):
        second = {**record(2, 369), 'free_component_ref': 'component-1'}
        self.assertEqual(combined_seconds([record(1, 400), second],
                                         {('free-a', 'component-1'): 3600}), 769)

    def test_segmented_time_uses_canonical_allocation(self):
        entry = record(1, 900, kind='weekly_page_reading',
                       segments=[{'actual_seconds': 40}, {'actual_seconds': 60}])
        self.assertEqual(combined_seconds([entry], {}), 100)

    def test_completion_without_recorded_time_does_not_suppress_native_award(self):
        for entry in (record(1, None), record(1, 0, completion_only=True)):
            self.assertEqual(combined_seconds([entry], {('free-a', 'component-1'): 3600}), 3600)

    def test_native_awards_are_scoped_to_canonical_owner_and_assignments(self):
        with patch('learner_api.home_free_courses.assigned_course_ids', return_value=['free-a']) as assigned, \
             patch('learner_api.home_free_courses.accepted_activity_seconds', return_value={}) as awards:
            self.assertEqual(actual_hours({'id': 77}, [record(1, 769)]), .2136)
        self.assertEqual(assigned.call_args.args[0].pk, 77)
        awards.assert_called_once_with(77, ['free-a'])

    def test_verified_free_lineage_only_is_removed_from_main_counts(self):
        modules = [{'id': value} for value in ('current:main', 'current:free', 'legacy:migrated', 'legacy:ambiguous')]
        db = MagicMock()
        with patch('learner_api.home_free_courses.connections', {'enrolment': db}), \
             patch('learner_api.home_free_courses.free_course_exclusions', return_value=({'free'}, {'migrated'})) as resolve:
            self.assertEqual(training_modules(modules, 77), [modules[0], modules[3]])
        self.assertEqual(resolve.call_args.args[1:], (77, ['main', 'free'], ['migrated', 'ambiguous']))
