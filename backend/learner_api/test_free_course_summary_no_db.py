"""Separate course counts use owned assignments and saved completion only."""
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.db import DatabaseError
from django.test import SimpleTestCase
from old_otjh.service import ServiceError

from . import free_course_summary as free, learning_progress


class FreeCourseSummaryTests(SimpleTestCase):
    def test_builder_standalone_and_history_match_free_tab_precedence(self):
        source = SimpleNamespace(pk=201, free_courses=[{'freeCourseId': ref} for ref in ('BUILDER', 'OLD', 'TREE', 'TREE')])
        cards = [{'id': 'current:M', 'moduleId': 'M', 'activityCount': 5, 'completedActivityCount': 2},
                 {'id': 'legacy:1', 'freeCourseId': 'BUILDER', 'activityCount': 90, 'completedActivityCount': 90},
                 {'id': 'legacy:2', 'freeCourseId': 'OLD', 'activityCount': 5, 'completedActivityCount': 3},
                 {'id': 'legacy:3', 'freeCourseId': 'TREE', 'activityCount': 100, 'completedActivityCount': 99}]
        original = deepcopy(cards)
        with patch.object(free, 'builder_free_courses', return_value=[{'freeCourseId': 'BUILDER', 'moduleId': 'M'}]) as builder, \
             patch.object(free, 'standalone_counts', return_value={
                 'OLD': {'total': 0, 'completed': 0, 'hasWeeks': False},
                 'TREE': {'total': 2, 'completed': 1, 'hasWeeks': True}}) as standalone:
            result = free.read_free_course_summary(source, cards, ['M'])
        self.assertEqual(result, {'modules': {'completed': 0, 'total': 3}, 'activities': {'completed': 6, 'total': 12}})
        builder.assert_called_once_with(['M'], include_content=False)
        standalone.assert_called_once_with(source, ['OLD', 'TREE'])
        self.assertEqual(cards, original)

    def test_history_only_and_empty_assignments_have_real_zero_counts(self):
        with patch.object(free, 'builder_free_courses', return_value=[]), patch.object(free, 'connection') as database:
            source = SimpleNamespace(free_courses=[])
            self.assertEqual(free.read_free_course_summary(source, [], []), {
                'modules': {'completed': 0, 'total': 0}, 'activities': {'completed': 0, 'total': 0}})
            cards = [{'id': 'legacy:1', 'freeCourseId': 'OLD', 'activityCount': 2, 'completedActivityCount': 2},
                     {'id': 'legacy:2', 'freeCourseId': 'EMPTY', 'activityCount': 0, 'completedActivityCount': 0}]
            self.assertEqual(free.read_free_course_summary(source, cards, [])['modules'], {'completed': 1, 'total': 2})
        database.cursor.assert_not_called()

    def test_missing_builder_progress_is_unavailable_instead_of_fabricated_zero(self):
        with patch.object(free, 'builder_free_courses', return_value=[{'freeCourseId': 'B', 'moduleId': 'M'}]):
            with self.assertRaises(ServiceError):
                free.read_free_course_summary(SimpleNamespace(free_courses=[]), [], ['M'])

    def test_standalone_reads_only_owned_weeks_and_credits_openable_active_components_once(self):
        source = SimpleNamespace(pk=201)
        weeks = [{'id': 'W', 'course_id': 'OWNED'}, {'id': 'GONE', 'course_id': 'OWNED', 'deleted_at': '2026-01-01'},
                 {'id': 'DETACHED', 'course_id': 'OWNED', 'library_state': 'library'}]
        def component(ref, ctype='reading', settings=None, **extra):
            return {'id': ref, 'free_module_id': 'W', 'type': ctype,
                    'settings_json': settings if settings is not None else {'readingContent': 'Synthetic content'}, **extra}
        components = [component('A'), component('A'), component('Q', 'quiz', {'linkedQuizId': 12}),
                      component('EMPTY', settings={}), component('UNLINKED', 'quiz', {}),
                      component('GONE', deleted_at='2026-01-01'), component('DETACHED', library_state='library')]
        cursor = MagicMock()
        cursor.__enter__.return_value = cursor
        with patch.object(free, 'connection', SimpleNamespace(cursor=lambda: cursor)), \
             patch.object(free, 'free_read_table', side_effect=lambda table: 'curriculum.' + table), \
             patch.object(free, 'rows_as_dicts', side_effect=[weeks, components]), \
             patch.object(free, 'progress_owner', return_value=17), \
             patch.object(free, 'completed_component_refs', return_value={'A', 'FOREIGN'}) as progress:
            result = free.standalone_counts(source, ['OWNED'])
        self.assertEqual(result, {'OWNED': {'total': 2, 'completed': 1, 'hasWeeks': True}})
        self.assertEqual(cursor.execute.call_args_list[0].args[1], ['OWNED'])
        self.assertEqual(cursor.execute.call_args_list[1].args[1], ['FREE-COURSES', 'W'])
        self.assertTrue(all(call.args[0].lstrip().startswith('SELECT') for call in cursor.execute.call_args_list))
        progress.assert_called_once_with(17)

    def test_unavailable_free_read_leaves_programme_counts_intact_and_opt_in_is_required(self):
        cards = [{'id': 'current:M', 'title': 'Programme', 'activityCount': 4, 'completedActivityCount': 1, 'progress': 25}]
        result = {'modules': cards, 'freeCourseCards': [], 'assignedModuleIds': ['M']}
        source, profile = SimpleNamespace(pk=201), SimpleNamespace(pk=17, enrolment_id=201)
        with patch('learner_api.my_learning.read_catalogue', return_value=result), \
             patch.object(free, 'read_free_course_summary', side_effect=DatabaseError('unavailable')) as read:
            programme = learning_progress.read_learning_progress(source, profile, owner={'id': 17})
            read.assert_not_called()
            combined = learning_progress.read_learning_progress(source, profile, owner={'id': 17}, include_free_courses=True)
        self.assertIsNone(combined.pop('freeCourses'))
        self.assertEqual(combined, programme)
        self.assertEqual(combined['activities'], {'completed': 1, 'total': 4})

    def test_content_availability_matches_the_free_course_viewer_rule(self):
        for field in ('videoUrl', 'audioUrl', 'resourceUrl', 'contentHtml'):
            self.assertTrue(free.has_content({'type': 'reading', field: 'available'}))
        self.assertFalse(free.has_content({'type': 'reading'}))
        self.assertFalse(free.has_content({'type': 'monthly-ksb-quiz', 'contentHtml': 'Description'}))
        self.assertTrue(free.has_content({'type': 'monthly-ksb-quiz', 'quizId': '12'}))

    def test_shared_free_course_keeps_completion_with_each_verified_learner(self):
        weeks = [{'id': 'W', 'course_id': 'SHARED'}]
        components = [{'id': 'A', 'free_module_id': 'W', 'type': 'reading',
                       'settings_json': {'readingContent': 'Synthetic content'}}]
        cursor = MagicMock()
        cursor.__enter__.return_value = cursor
        owners = {401: 51, 402: 52}
        with patch.object(free, 'connection', SimpleNamespace(cursor=lambda: cursor)), \
             patch.object(free, 'free_read_table', side_effect=lambda table: 'curriculum.' + table), \
             patch.object(free, 'builder_free_courses', return_value=[]), \
             patch.object(free, 'rows_as_dicts', side_effect=[weeks, components] * 6), \
             patch.object(free, 'progress_owner', side_effect=lambda source: owners[source.pk]), \
             patch.object(free, 'completed_component_refs', side_effect=lambda owner: {'A'} if owner == 51 else set()) as progress:
            for kind in ('commercial', 'apprenticeship'):
                for source_id, expected_done in ((401, 1), (402, 0), (401, 1)):
                    with self.subTest(kind=kind, source_id=source_id):
                        source = SimpleNamespace(pk=source_id, learner_type=kind, free_courses=[{'freeCourseId': 'SHARED'}])
                        result = free.read_free_course_summary(source, [], [])
                        self.assertEqual(result, {'modules': {'completed': expected_done, 'total': 1},
                                                  'activities': {'completed': expected_done, 'total': 1}})
        self.assertEqual([call.args[0] for call in progress.call_args_list], [51, 52, 51, 51, 52, 51])
