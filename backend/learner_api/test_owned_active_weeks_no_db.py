"""Learner week display must not resurrect historical plan weeks or ownership."""
from copy import deepcopy
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from django.db import DatabaseError
from . import learner_detail as reader


class OwnedActiveWeeksTests(SimpleTestCase):
    def test_missing_structured_schedule_does_not_fabricate_elapsed_current_week(self):
        from . import visible_week_schedule
        detail = {'week': [{'moduleId': 'M', 'weekId': 'W'}], 'currentWeek': 'Week 39'}
        with patch.object(visible_week_schedule, 'connections', {'enrolment': MagicMock()}), \
             patch.object(visible_week_schedule, 'read_builder_activity_dates'):
            visible_week_schedule.annotate_visible_week_schedule(detail, today='2026-12-16')
        self.assertIsNone(detail['currentWeek'])
        self.assertIsNone(detail['week'][0]['startDate'])

    def test_failed_current_read_never_falls_back_to_historical_week_list(self):
        connection = MagicMock()
        connection.cursor.side_effect = DatabaseError('Unavailable')
        with patch.object(reader, 'connections', {'enrolment': connection}), self.assertRaises(DatabaseError):
            reader._resolve_from_master(['Module'], [{'moduleId': 'M', 'weekId': 'INACTIVE'}], [],
                assigned_modules=[{'moduleId': 'M'}], plan_owned_only=True)

    def test_current_week_uses_delivery_window_without_changing_hours_or_components(self):
        from . import visible_week_schedule
        detail = {'week': [{'module': 'Module', 'week': f'Week {i}', 'moduleId': 'M', 'weekId': f'W{i}'}
                           for i in range(1, 18)], 'currentWeek': 'Week 39', 'completedOtjh': '123',
                  'components': [{'componentId': 'C', 'weekId': 'W11'}]}
        original = deepcopy(detail)
        def dates(cursor, module_ids, *, week_windows):
            week_windows.update({('M', f'W{i}'): {'start': '2026-12-16' if i == 11 else None,
                                                'end': '2026-12-22' if i == 11 else None}
                                 for i in range(1, 18)})
        with patch.object(visible_week_schedule, 'connections', {'enrolment': MagicMock()}), \
             patch.object(visible_week_schedule, 'read_builder_activity_dates', side_effect=dates):
            visible_week_schedule.annotate_visible_week_schedule(detail, today='2026-12-16')
            self.assertEqual(detail['currentWeek'], 'Week 11')
            self.assertEqual(detail['completedOtjh'], original['completedOtjh'])
            self.assertEqual(detail['components'], original['components'])
            visible_week_schedule.annotate_visible_week_schedule(detail, today='2026-12-23')
            self.assertIsNone(detail['currentWeek'])

    def resolve(self, plan, weeks, components, **options):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        def fetch():
            sql, params = cursor.execute.call_args.args
            if 'SELECT m.module_catalogue_id, m.title' in sql:
                return [('M', 'Module'), ('OTHER', 'Other')]
            if 'FROM curriculum.weeks WHERE' in sql:
                self.assertIn("lower(btrim(coalesce(weeks.status, ''))) <> 'inactive'", sql)
                return weeks
            if 'FROM curriculum.components WHERE' in sql:
                self.assertIn("lower(btrim(coalesce(components.status, ''))) <> 'inactive'", sql)
                return [row for row in components if row[0] in params[0]]
            return []
        cursor.fetchall.side_effect = fetch
        before = deepcopy(plan)
        with patch.object(reader, 'connections', {'enrolment': connection}), patch.object(
                reader, 'read_sql', side_effect=lambda sql, *_: sql):
            result = reader._resolve_from_master([], [], [], assigned_modules=plan,
                compact=True, strict=True, plan_owned_only=True, live_session_ids=False, **options)
        self.assertEqual(plan, before)
        for call in cursor.execute.call_args_list:
            self.assertTrue(call.args[0].lstrip().startswith(('SELECT', 'WITH')))
        return result

    @staticmethod
    def component(cid, week, module='M', kind='reading'):
        return (cid, week, module, kind, cid, '', {}, None, 1, None, False, None, False)

    def test_inactive_history_does_not_number_weeks_and_empty_special_weeks_survive(self):
        plan = [{'moduleId': 'M', 'weeks': [
            {'weekId': 'OLD', 'components': [{'componentId': 'C'}]},
            {'weekId': 'W', 'components': []}]}]
        weeks = [('EVENT', 'M', 'London Master Class Event', 1, 0),
                 ('W', 'M', 'Current title', 2, 1),
                 ('READ', 'M', 'Reading Week', 3, 2),
                 ('EMPTY', 'M', 'Empty week', 4, 3)]
        for options in ({}, {'identities_only': True}, {'compact_content': True},
                        {'monthly_content': True}, {'week_ids': ['W']},
                        {'identities_only': True, 'catalogue_facts': True,
                         'resolved_metadata': {'module_titles': {'M': 'Module'}, 'weeks': weeks,
                                               'schedule_components': [], 'quiz_links': {}}}):
            with self.subTest(options=options):
                _, visible, components = self.resolve(plan, weeks, [self.component('C', 'W')], **options)
                self.assertEqual([w['weekId'] for w in visible], ['EVENT', 'W', 'READ', 'EMPTY'])
                self.assertEqual([(c['componentId'], c['weekId']) for c in components], [('C', 'W')])

    def test_unverified_or_foreign_parent_cannot_resurrect_inactive_week(self):
        plan = [{'moduleId': 'M', 'weeks': [
            {'weekId': 'OLD', 'components': [{'componentId': 'C'}, {'componentId': 'FOREIGN'}]},
            {'weekId': 'ACTIVE', 'components': [{'componentId': 'FALLBACK'}]}]}]
        _, weeks, components = self.resolve(plan, [('ACTIVE', 'M', 'Week', 1, 0)], [
            self.component('C', 'MISSING'), self.component('FOREIGN', 'ACTIVE', 'OTHER'),
            self.component('FALLBACK', 'OTHER-WEEK', 'OTHER'), self.component('UNOWNED', 'ACTIVE')])
        self.assertEqual([c['componentId'] for c in components], ['FALLBACK'])
        self.assertEqual(components[0]['moduleId'], 'M')

    def test_duplicate_ownership_is_still_denied(self):
        plan = [{'moduleId': 'M', 'weeks': [
            {'weekId': w, 'components': [{'componentId': 'C'}]} for w in ('OLD', 'ACTIVE')]}]
        self.assertEqual(self.resolve(plan, [('ACTIVE', 'M', 'Week', 1, 0)],
                                     [self.component('C', 'ACTIVE')])[2], [])
