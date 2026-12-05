"""Upcoming sessions follow current assignments, not historical memberships."""
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from . import training_plan_dashboard as plan


class UpcomingAssignmentScopeTests(SimpleTestCase):
    NOW = datetime(2026, 10, 14, 9, tzinfo=timezone.utc)
    MODULES = {
        'SOCIAL': 'Social Media',
        'IMPACT': 'Marketing Impact and Planning',
        'ADDED': 'New group module',
    }

    def setUp(self):
        self.preset = []
        self.group_read = self.enterContext(patch(
            'learner_api.learning_plan.learner_group_module_ids', side_effect=lambda source: list(self.preset)))
        self.cursor = MagicMock()
        connection = MagicMock()
        connection.cursor.return_value.__enter__.return_value = self.cursor
        self.enterContext(patch.object(plan, 'connections', {'enrolment': connection}))
        self.history = self.enterContext(patch.object(
            plan.canonical_learning, 'curriculum_module_ids_for', return_value=['IMPACT']))
        self.enterContext(patch.object(plan, '_builder_subject_metadata', side_effect=lambda cursor, refs: (
            {}, {ref: {'id': ref[8:], 'title': self.MODULES[ref[8:]]} for ref in refs})))
        self.sessions = self.enterContext(patch.object(
            plan, '_plan_session_rows', side_effect=lambda cursor, email, ids, **kwargs: [
                self.session(module_id) for module_id in self.MODULES if module_id in ids]))
        self.enterContext(patch('learner_api.home_session_components.upcoming_session_components',
                                side_effect=lambda cursor, sessions: {
                                    (row['module_id'], row['occurrence_id']): f"activity-{row['module_id']}"
                                    for row in sessions}))
        self.deadlines = self.enterContext(patch(
            'learner_api.overview_week.upcoming_assignment_deadlines', return_value=[]))
        self.reviews = self.enterContext(patch.object(plan, 'plan_reviews', return_value=[]))

    def source(self, saved_plan, kind='commercial', learner_id=101):
        return SimpleNamespace(
            pk=learner_id, learner_type=kind, email=f'learner-{learner_id}@example.test',
            programme='Programme', group='Group', group_id='G1',
            training_plan=saved_plan if kind == 'commercial' else None,
            learning_plan=saved_plan if kind == 'apprenticeship' else None,
            _canonical_training_plan=saved_plan or [],
            _canonical_profile={'id': learner_id}, _case_file_profile=SimpleNamespace(id=learner_id),
        )

    def session(self, module_id):
        start = datetime(2026, 10, 20, 9)
        return dict(session_id=f'series-{module_id}', module_id=module_id,
                    module_title=self.MODULES[module_id], start_datetime=start,
                    duration_minutes=60, series_join_url=None, repeat_pattern='none',
                    series_status='scheduled', occurrence_id=module_id,
                    scheduled_start=start, scheduled_end=None, join_url=None,
                    status='scheduled', attended=None)

    def upcoming(self, source):
        return plan.read_upcoming(source, now=self.NOW)['events']

    def test_historical_membership_cannot_add_a_session_outside_the_current_plan(self):
        for kind in ('commercial', 'apprenticeship'):
            with self.subTest(kind=kind):
                source = self.source([{'moduleId': 'SOCIAL'}], kind)
                self.assertEqual(self.upcoming(source), [{
                    'id': 'SOCIAL', 'type': 'session', 'title': 'Social Media',
                    'date': '2026-10-20T09:00:00+00:00', 'componentId': 'activity-SOCIAL',
                }])

    def test_upcoming_includes_current_group_without_changing_explicit_saved_plan(self):
        self.preset = ['SOCIAL', 'IMPACT', 'ADDED']
        source = self.source([{'moduleId': 'SOCIAL', 'assignmentMode': 'explicit'}])
        self.assertEqual({event['id'] for event in self.upcoming(source)}, {'SOCIAL', 'IMPACT', 'ADDED'})
        self.assertEqual(source._canonical_training_plan, [{'moduleId': 'SOCIAL', 'assignmentMode': 'explicit'}])

    def test_commercial_learners_do_not_restore_a_retired_learning_plan_fallback(self):
        source = self.source(None)
        source.learning_plan = [{'moduleId': 'SOCIAL', 'assignmentMode': 'explicit'}]
        self.assertEqual(self.upcoming(source), [])

    def test_empty_saved_plans_include_group_sessions_without_persisting_assignments(self):
        self.preset = ['SOCIAL', 'IMPACT']
        self.deadlines.return_value = [{'id': 'essay', 'title': 'Essay', 'date': '2026-10-20'}]
        self.reviews.return_value = [{'id': 'review', 'title': 'Progress Review', 'status': 'scheduled',
                                     'scheduledDate': '2026-10-21', 'scheduledTime': '10:00'}]
        for kind in ('commercial', 'apprenticeship'):
            with self.subTest(kind=kind):
                source = self.source([], kind)
                events = self.upcoming(source)
                self.assertEqual([event['type'] for event in events], ['session', 'session', 'assignment', 'review'])
                self.assertEqual(source._canonical_training_plan, [])

    def test_modules_added_to_the_group_remain_upcoming(self):
        self.preset = ['SOCIAL', 'ADDED']
        source = self.source([{'moduleId': 'SOCIAL'}])
        self.assertEqual({event['id'] for event in self.upcoming(source)}, {'SOCIAL', 'ADDED'})

    def test_unsaved_plans_include_current_group_but_not_historical_membership(self):
        self.preset = ['SOCIAL']
        self.assertEqual([event['id'] for event in self.upcoming(self.source(None))], ['SOCIAL'])

    def test_assignments_do_not_leak_between_learners(self):
        first = self.source([{'moduleId': 'SOCIAL', 'assignmentMode': 'explicit'}])
        second = self.source([{'moduleId': 'IMPACT', 'assignmentMode': 'explicit'}], learner_id=102)
        self.assertEqual([event['id'] for event in self.upcoming(first)], ['SOCIAL'])
        self.assertEqual([event['id'] for event in self.upcoming(second)], ['IMPACT'])

    def test_a_historical_subject_is_still_shown_when_currently_assigned(self):
        source = self.source([{'moduleId': module_id, 'assignmentMode': 'explicit'}
                              for module_id in ('SOCIAL', 'IMPACT')])
        self.assertEqual({event['id'] for event in self.upcoming(source)}, {'SOCIAL', 'IMPACT'})

    def test_plan_module_lookup_does_not_restore_imported_membership(self):
        source = self.source([{'moduleId': 'SOCIAL', 'assignmentMode': 'explicit'}])
        ids, _ = plan.plan_module_ids(self.cursor, source, source._canonical_profile)
        self.assertEqual(set(ids), {'SOCIAL'})
        self.history.assert_not_called()
