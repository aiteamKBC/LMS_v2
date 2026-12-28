"""Identity-based Overview exclusions; all database reads are test doubles."""
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.db import DatabaseError
from django.test import SimpleTestCase

from . import dashboard_course_visibility as visibility


class DashboardCourseVisibilityTests(SimpleTestCase):
    def payload(self):
        modules = [
            {'id': 'legacy:10', 'moduleId': 'OLD-FREE', 'title': 'Same title', 'activities': {'total': 4}},
            {'id': 'legacy:20', 'moduleId': 'OLD-PLAN', 'title': 'Same title', 'activities': {'total': 3}},
            {'id': 'current:FREE-1', 'moduleId': 'FREE-1', 'title': 'Standalone'},
            {'id': 'current:PLAN-1', 'moduleId': 'PLAN-1', 'title': 'Current plan'},
        ]
        return {'modules': modules, 'programme': [
            {'id': r['id'], 'title': r['title'], 'percent': 50} for r in modules
        ], 'metrics': {'ksb': {'completed': 7, 'total': 9}},
            'hours': {'months': [{'completed': 3}], 'planned': 10},
            'attendance': {'sessions': 12}, 'reviews': {'completed': 2}}

    def filter(self, payload, *, owner=700, excluded=(set(), set()), historical=None):
        connection = MagicMock()
        with patch.object(visibility, 'connections', {'enrolment': connection}), \
             patch.object(visibility, 'free_course_exclusions', return_value=excluded) as classify, \
             patch.object(visibility, 'historical_free_course_ids', return_value=historical or {}):
            result = visibility.without_free_course_charts(payload, SimpleNamespace(_canonical_profile={'id': owner}))
        return result, classify

    def test_removes_native_and_previous_free_courses_from_both_lists_without_matching_titles(self):
        payload = self.payload()
        before = deepcopy(payload)
        result, classify = self.filter(payload, excluded=({'FREE-1'}, {'10'}))
        for section in ('modules', 'programme'):
            self.assertEqual([r['id'] for r in result[section]], ['legacy:20', 'current:PLAN-1'])
        self.assertEqual(payload, before)
        for section in ('metrics', 'hours', 'attendance', 'reviews'):
            self.assertIs(result[section], payload[section])
        self.assertEqual(classify.call_args.args[1], 700)
        self.assertEqual(set(classify.call_args.args[3]), {'10', '20'})

    def test_explicit_historical_free_classification_is_respected(self):
        result, _ = self.filter(self.payload(), historical={'legacy:10': 'FREE-MOVED'})
        for section in ('modules', 'programme'):
            self.assertNotIn('legacy:10', [r['id'] for r in result[section]])
            self.assertIn('legacy:20', [r['id'] for r in result[section]])

    def test_programme_only_historical_rows_are_also_classified(self):
        payload = {'modules': [], 'programme': [{'id': 'legacy:10', 'title': 'Free course', 'percent': 0}]}
        result, _ = self.filter(payload, excluded=(set(), {'10'}))
        self.assertEqual(result, {'modules': [], 'programme': []})

    def test_same_subject_is_hidden_in_both_lists_when_only_picker_has_module_identity(self):
        payload = {'modules': [{'id': 'legacy:10', 'moduleId': 'FREE-1', 'title': 'Standalone'}],
                   'programme': [{'id': 'legacy:10', 'title': 'Standalone', 'percent': 0}]}
        result, _ = self.filter(payload, excluded=({'FREE-1'}, set()))
        self.assertEqual(result, {'modules': [], 'programme': []})

    def test_other_learner_uses_its_own_classification_and_ordinary_history_survives(self):
        result, classify = self.filter(self.payload(), owner=701)
        self.assertEqual(result, self.payload())
        self.assertEqual(classify.call_args.args[1], 701)

    def test_empty_payload_does_not_query_or_add_fields(self):
        payload = {'modules': [], 'programme': [], 'metrics': {}}
        with patch.object(visibility, 'connections', {}) as connections:
            self.assertIs(visibility.without_free_course_charts(payload, object()), payload)
            self.assertEqual(connections, {})

    def test_unavailable_classification_does_not_silently_return_unfiltered_success(self):
        with patch.object(visibility, 'connections', {'enrolment': MagicMock()}), \
             patch.object(visibility, 'free_course_exclusions', side_effect=DatabaseError('offline')):
            with self.assertRaises(DatabaseError):
                visibility.without_free_course_charts(self.payload(), SimpleNamespace(_canonical_profile={'id': 700}))
