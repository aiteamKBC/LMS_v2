"""Raw SQL calendar regressions; all database reads are test doubles."""
import json
from datetime import date
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import RequestFactory, SimpleTestCase

from curriculum_api.views import module_session_plan_for_count
from curriculum_api.weekly_schedule import normalise_weekly_schedule
from .weekly_calendar import normalise_projected_calendar
from .calendar_3d2_test_support import prepared_modules


class WeeklyJsonNullTests(SimpleTestCase):
    def test_zero_module_normalized_plan_returns_the_empty_contract_without_hours(self):
        from coach_api.weekly_learning import read_weekly_learning
        source = SimpleNamespace(pk=101, email='synthetic@example.test',
                                 _canonical_profile={'id': 248, 'enrolment_id': 101},
                                 _canonical_training_plan=[])
        with patch('coach_api.weekly_learning.connections'), \
             patch('learner_api.learning_plan._effective_plan_ids', return_value=[]), \
             patch('learner_api.canonical_learning.curriculum_module_ids_for', return_value=[]), \
             patch('learner_api.canonical_learning.weekly_hour_records') as hours, \
             patch('learner_api.training_plan_dashboard.rows', side_effect=[[], []]), \
             patch('learner_api.training_plan_dashboard.attach_curriculum_slots'):
            result = read_weekly_learning(SimpleNamespace(source=source, profile=MagicMock()))
        self.assertEqual(result, {'modules': [], 'weeks': [], 'selectedWeek': None})
        hours.assert_not_called()

    def test_initial_module_prefers_effective_plan_but_history_stays_selectable(self):
        from datetime import datetime, timezone
        from coach_api.weekly_learning import read_weekly_learning
        modules = [{**self.module, 'id': 'OLD', 'title': 'Historical course', 'start_date': date(2026, 9, 1)},
                   {**self.module, 'id': 'CURRENT', 'title': 'Assigned course'}]
        authored = [{'id': f'{row["id"]}-W{i}', 'module_catalogue_id': row['id'], 'week_number': i,
                     'title': f'Week {i}', 'holiday_note_enabled': False} for row in modules for i in (1, 2)]
        source = SimpleNamespace(pk=101, email='synthetic@example.test',
                                 _canonical_profile={'id': 248, 'enrolment_id': 101},
                                 _canonical_training_plan=[{'moduleId': 'CURRENT'}])
        profile = MagicMock(enrolment_id=101)
        profile.progress_entries.filter.return_value.filter.return_value.values.return_value = []
        for requested, expected in ((None, 'CURRENT'), ('OLD', 'OLD')):
            with self.subTest(requested=requested), \
                 patch('coach_api.weekly_learning.datetime', wraps=datetime) as clock, \
                 patch('coach_api.weekly_learning.connections'), \
                 patch('coach_api.weekly_learning.read_weekly_live_evidence', return_value=([], [])), \
                 patch('learner_api.canonical_learning.curriculum_module_ids_for', return_value=['OLD']), \
                 patch('learner_api.canonical_learning.weekly_hour_records', return_value=[]), \
                 patch('learner_api.training_plan_dashboard.rows', side_effect=[modules, authored, [], [], []]), \
                 patch('learner_api.weekly_calendar.prepare_weekly_calendars',
                       side_effect=prepared_modules):
                clock.now.return_value = datetime(2026, 10, 8, 12, tzinfo=timezone.utc)
                result = read_weekly_learning(SimpleNamespace(source=source, profile=profile), module_id=requested)
            self.assertEqual({week['moduleId'] for week in result['weeks']}, {'CURRENT', 'OLD'})
            selected = next(week for week in result['weeks'] if week['id'] == result['selectedWeek']['weekId'])
            self.assertEqual(selected['moduleId'], expected)

    module = {
        'id': 'MOD-20260911110642658914', 'title': 'Synthetic module',
        'start_date': date(2026, 10, 1), 'end_date': date(2026, 11, 30),
        'weeks_number': 2, 'sessions_number': 2, 'cohort_id': None,
        'session_week_day': 'Thursday', 'session_start_time': '09:00',
        'session_end_time': '11:00',
    }

    def plan(self, **values):
        return module_session_plan_for_count(prepared_modules([{**self.module, **values}])[0], 2, holidays=[])

    def test_sql_and_json_null_match_canonical_thursday_fallback(self):
        expected = module_session_plan_for_count(self.module, 2, holidays=[])
        for value in (None, 'null', ' null '):
            with self.subTest(value=value):
                actual = self.plan(weekly_schedule=value)
                self.assertEqual(actual, expected)
                self.assertEqual(actual['sessions'][0]['day'], 'Thursday')
                self.assertEqual(actual['sessions'][0]['startTime'], '09:00')
                self.assertEqual(actual['sessions'][0]['endTime'], '11:00')

    def test_custom_schedule_retains_canonical_plan(self):
        slots = [{'day': 'Tuesday', 'startTime': '13:00', 'endTime': '14:00'}]
        self.assertEqual(self.plan(weekly_schedule=json.dumps(slots)), self.plan(weekly_schedule=slots))
        self.assertEqual(self.plan(weekly_schedule=slots)['sessions'][0]['day'], 'Tuesday')

    def test_invalid_schedules_still_reach_strict_validator(self):
        for value in (json.dumps([{}] * 8), '[broken', '{}', 'false', '"null"'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.plan(weekly_schedule=value)
        with self.assertRaises(ValueError):
            normalise_weekly_schedule('null')  # validator itself remains strict

    def test_null_holidays_and_overrides_match_absent_fields(self):
        for value in (None, 'null'):
            self.assertEqual(self.plan(session_holidays=value, session_overrides=value), self.plan())

    def test_manual_holidays_are_excluded_and_overrides_match_native_calendar(self):
        holidays = [{'id': 'H1', 'label': 'Synthetic closure', 'startDate': '2026-10-01'}]
        overrides = {'2': {'date': '2026-10-09', 'startTime': '10:00', 'endTime': '11:00', 'durationMinutes': 60}}
        self.assertEqual(self.plan(session_holidays=json.dumps(holidays), session_overrides=json.dumps(overrides)),
                         self.plan(session_holidays=holidays, session_overrides=overrides))
        actual = self.plan(session_holidays=json.dumps(holidays), session_overrides=json.dumps(overrides))
        # Approved merge policy: retain manual closure input but exclude it
        # from delivery calculations, for both decoded and JSON inputs.
        self.assertEqual(actual['slots'][0]['holidays'], [])
        self.assertEqual(holidays, [{'id': 'H1', 'label': 'Synthetic closure', 'startDate': '2026-10-01'}])
        self.assertEqual(actual['sessions'][1]['date'], '2026-10-09')

    def test_projection_decodes_without_mutating_source(self):
        original = {**self.module, 'weekly_schedule': 'null'}
        self.assertIsNone(normalise_projected_calendar(original)['weekly_schedule'])
        self.assertEqual(original['weekly_schedule'], 'null')

    def test_api_null_boundary_returns_200_but_invalid_schedule_returns_503(self):
        from . import dashboard_weekly as weekly
        view = weekly.dashboard_weekly
        while hasattr(view, '__wrapped__'):
            view = view.__wrapped__
        model = MagicMock()
        model.DoesNotExist = type('MissingSource', (Exception,), {})
        for value, status in (('null', 200), ('[broken', 503), (json.dumps([{}] * 8), 503)):
            def read(*args, **kwargs):
                plan = self.plan(weekly_schedule=value)
                return {'weeks': plan['slots'], 'selectedWeek': None}
            with self.subTest(value=value), \
                 patch.dict(weekly.SOURCE_MODELS, {'commercial': model}), \
                 patch.object(weekly, 'read_dashboard_weekly', side_effect=read):
                response = view(RequestFactory().get('/weekly'), 'commercial', 101)
            self.assertEqual(response.status_code, status)

    def test_assigned_module_and_multi_module_navigation_use_real_scheduler(self):
        from coach_api.weekly_learning import read_weekly_learning
        modules = [{**self.module, 'weekly_schedule': 'null', 'session_holidays': 'null', 'session_overrides': 'null'},
                   {**self.module, 'id': 'OTHER', 'title': 'Other module', 'weekly_schedule': 'null'}]
        ids = [row['id'] for row in modules]
        authored = [{'id': f'{mid}-W{i}', 'module_catalogue_id': mid, 'week_number': i,
                     'title': f'Week {i}', 'holiday_note_enabled': False} for mid in ids for i in (1, 2)]
        source = SimpleNamespace(pk=101, email='synthetic@example.test',
                                 _canonical_profile={'id': 248, 'enrolment_id': 101},
                                 _canonical_training_plan=[{'moduleId': mid} for mid in ids])
        profile = MagicMock(enrolment_id=101)
        profile.progress_entries.filter.return_value.filter.return_value.values.return_value = []
        context = SimpleNamespace(source=source, profile=profile)
        for mid in ids:
            with self.subTest(module=mid), \
                 patch('coach_api.weekly_learning.connections'), \
                 patch('coach_api.weekly_learning.read_weekly_live_evidence', return_value=([], [])), \
                 patch('learner_api.canonical_learning.curriculum_module_ids_for', return_value=[]), \
                 patch('learner_api.canonical_learning.weekly_hour_records', return_value=[]), \
                 patch('learner_api.training_plan_dashboard.rows', side_effect=[modules, authored, [], [], []]), \
                 patch('learner_api.weekly_calendar.prepare_weekly_calendars', side_effect=prepared_modules):
                result = read_weekly_learning(context, module_id=mid)
            self.assertEqual({row['moduleId'] for row in result['weeks']}, set(ids))
            self.assertEqual(len(result['weeks']), 4)
            self.assertEqual(next(week['moduleId'] for week in result['weeks'] if week['id'] == result['selectedWeek']['weekId']), mid)
