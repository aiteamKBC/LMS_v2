"""Progress uses canonical Free Course assignments, independently of Training."""
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch

from django.db import DatabaseError
from django.test import SimpleTestCase

from . import free_course_summary as free, free_courses_view as view, learning_progress


def catalogue():
    return ({'FREE': {'id': 'FREE'}, 'EMPTY': {'id': 'EMPTY'}},
            [{'id': 'W', 'course_id': 'FREE'}],
            [{'id': 'A', 'free_module_id': 'W'}, {'id': 'B', 'free_module_id': 'W'}])


class FreeCourseSummaryTests(SimpleTestCase):
    def test_current_assignments_are_counted_without_legacy_json_or_module_ids(self):
        profile = SimpleNamespace(pk=17, enrolment_id=201)
        rows = catalogue()
        before = deepcopy(rows)
        with patch.object(free, 'assigned_course_ids', return_value=['FREE', 'EMPTY']) as assigned, \
             patch.object(free, '_scoped_rows', return_value=rows) as scoped, \
             patch.object(free, '_completed_refs', return_value={('FREE', 'A'), ('OTHER', 'B')}) as completed, \
             patch.object(free.free_course_history, 'activities', return_value=[]) as history:
            result = free.read_free_course_summary(profile)
        self.assertEqual(result, {'modules': {'completed': 0, 'total': 2},
                                  'activities': {'completed': 1, 'total': 2}})
        assigned.assert_called_once_with(profile)
        scoped.assert_called_once_with(['FREE', 'EMPTY'], include_component_settings=False)
        completed.assert_called_once_with(17, ['FREE', 'EMPTY'])
        history.assert_called_once_with(17, ['FREE', 'EMPTY'])
        self.assertEqual(rows, before)

    def test_no_assignments_is_zero_without_catalogue_or_progress_reads(self):
        with patch.object(free, 'assigned_course_ids', return_value=[]), \
             patch.object(free, '_scoped_rows') as scoped, \
             patch.object(free, '_completed_refs') as completed, \
             patch.object(free.free_course_history, 'activities') as history:
            self.assertEqual(free.read_free_course_summary(SimpleNamespace(pk=17)), {
                'modules': {'completed': 0, 'total': 0}, 'activities': {'completed': 0, 'total': 0}})
        scoped.assert_not_called()
        completed.assert_not_called()
        history.assert_not_called()

    def test_history_replaces_linked_native_activity_once_and_retains_unlinked_history(self):
        historical = [
            {'free_course_ref': 'FREE', 'existing_free_component_ref': 'A', 'completed': True},
            {'free_course_ref': 'FREE', 'existing_free_component_ref': None, 'completed': True},
        ]
        with patch.object(free, 'assigned_course_ids', return_value=['FREE', 'EMPTY']), \
             patch.object(free, '_scoped_rows', return_value=catalogue()), \
             patch.object(free, '_completed_refs', return_value={('FREE', 'A'), ('FREE', 'B')}), \
             patch.object(free.free_course_history, 'activities', return_value=historical):
            result = free.read_free_course_summary(SimpleNamespace(pk=17))
        self.assertEqual(result, {'modules': {'completed': 1, 'total': 2},
                                  'activities': {'completed': 3, 'total': 3}})

    def test_hidden_courses_weeks_and_components_use_the_same_lifecycle_filter_as_cards(self):
        courses = [{'id': 'FREE'}, {'id': 'ARCHIVED', 'status': 'archived'}]
        weeks = [{'id': 'W', 'course_id': 'FREE'}, {'id': 'GONE', 'course_id': 'FREE', 'status': 'inactive'},
                 {'id': 'WA', 'course_id': 'ARCHIVED'}]
        components = [{'id': 'A', 'free_module_id': 'W'}, {'id': 'B', 'free_module_id': 'W', 'status': 'inactive'},
                      {'id': 'C', 'free_module_id': 'GONE'}, {'id': 'D', 'free_module_id': 'WA'}]
        with patch.object(free, 'assigned_course_ids', return_value=['FREE', 'ARCHIVED', 'MISSING']), \
             patch.object(view, '_catalogue_batch', return_value=(courses, weeks, components)), \
             patch.object(free, '_completed_refs', return_value={('FREE', 'A')}), \
             patch.object(free.free_course_history, 'activities', return_value=[]) as history:
            result = free.read_free_course_summary(SimpleNamespace(pk=17))
        self.assertEqual(result, {'modules': {'completed': 1, 'total': 1},
                                  'activities': {'completed': 1, 'total': 1}})
        history.assert_called_once_with(17, ['FREE'])

    def test_shared_course_keeps_completions_with_each_profile_for_both_learner_kinds(self):
        with patch.object(free, 'assigned_course_ids', return_value=['FREE', 'EMPTY']), \
             patch.object(free, '_scoped_rows', side_effect=lambda *args, **kwargs: catalogue()), \
             patch.object(free, '_completed_refs', side_effect=lambda owner, ids: {('FREE', 'A')} if owner == 51 else set()) as completed, \
             patch.object(free.free_course_history, 'activities', return_value=[]):
            for kind in ('commercial', 'apprenticeship'):
                for profile_id, expected_done in ((51, 1), (52, 0), (51, 1)):
                    with self.subTest(kind=kind, profile_id=profile_id):
                        result = free.read_free_course_summary(SimpleNamespace(pk=profile_id, learner_type=kind))
                        self.assertEqual(result['activities'], {'completed': expected_done, 'total': 2})
        self.assertEqual([call.args[0] for call in completed.call_args_list], [51, 52, 51, 51, 52, 51])

    def test_four_training_modules_stay_separate_from_canonical_free_course_counts(self):
        cards = [{'id': f'current:M{i}', 'title': f'Training {i}', 'activityCount': 3,
                  'completedActivityCount': 1, 'progress': 33.33} for i in range(4)]
        # Neither stale enrolment JSON nor old free cards supplies entitlement/counts.
        result = {'modules': cards, 'freeCourseCards': [{'activityCount': 999}], 'assignedModuleIds': ['M0']}
        for kind in ('commercial', 'apprenticeship'):
            with self.subTest(kind=kind), \
                 patch('learner_api.my_learning.read_catalogue', return_value=deepcopy(result)), \
                 patch.object(free, 'assigned_course_ids', return_value=['FREE', 'EMPTY']), \
                 patch.object(free, '_scoped_rows', return_value=catalogue()), \
                 patch.object(free, '_completed_refs', return_value={('FREE', 'A')}), \
                 patch.object(free.free_course_history, 'activities', return_value=[]):
                snapshot = learning_progress.read_learning_progress(
                    SimpleNamespace(pk=201, learner_type=kind, free_courses=[]),
                    SimpleNamespace(pk=17, enrolment_id=201), owner={'id': 17}, include_free_courses=True)
            self.assertEqual(snapshot['activities'], {'completed': 4, 'total': 12})
            self.assertEqual(snapshot['moduleTotals'], {'completed': 0, 'total': 4})
            self.assertEqual(snapshot['freeCourses'], {'modules': {'completed': 0, 'total': 2},
                                                     'activities': {'completed': 1, 'total': 2}})

    def test_unavailable_free_read_leaves_programme_counts_intact_and_opt_in_is_required(self):
        cards = [{'id': 'current:M', 'title': 'Programme', 'activityCount': 4, 'completedActivityCount': 1, 'progress': 25}]
        result = {'modules': cards, 'freeCourseCards': [], 'assignedModuleIds': ['M']}
        source, profile = SimpleNamespace(pk=201), SimpleNamespace(pk=17, enrolment_id=201)
        with patch('learner_api.my_learning.read_catalogue', return_value=result), \
             patch.object(free, 'read_free_course_summary', side_effect=DatabaseError('unavailable')) as read:
            programme = learning_progress.read_learning_progress(source, profile, owner={'id': 17})
            read.assert_not_called()
            combined = learning_progress.read_learning_progress(source, profile, owner={'id': 17}, include_free_courses=True)
            read.assert_called_once_with(profile)
        self.assertIsNone(combined.pop('freeCourses'))
        self.assertEqual(combined, programme)
        self.assertEqual(combined['activities'], {'completed': 1, 'total': 4})

    def test_storage_errors_are_not_zero_counts(self):
        for failing in ('assigned_course_ids', '_scoped_rows', '_completed_refs'):
            with self.subTest(failing=failing), \
                 patch.object(free, 'assigned_course_ids', return_value=['FREE']), \
                 patch.object(free, '_scoped_rows', return_value=catalogue()), \
                 patch.object(free, '_completed_refs', return_value=set()), \
                 patch.object(free, failing, side_effect=DatabaseError('unavailable')):
                with self.assertRaises(DatabaseError):
                    free.read_free_course_summary(SimpleNamespace(pk=17))
