"""Student calendar weeks retain authored content and individual meetings."""
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from coach_api import weekly_learning
from curriculum_api.study_weeks import build_study_week_plan
from learner_api import dashboard_weekly


class CalendarWeeklyTests(SimpleTestCase):
    def setUp(self):
        self.module = dict(id='M1', title='Synthetic research methods',
                           start_date=date(2026, 11, 23), end_date=date(2027, 1, 31),
                           weeks_number=10, sessions_number=20, cohort_id='COHORT1',
                           session_week_day='Monday, Wednesday', session_start_time='10:00',
                           session_end_time='12:00', weekly_schedule=[], session_holidays={},
                           session_overrides={}, source_weekly_display=None)
        self.calendar = dict(week_boundary_mode='calendar', week_starts_on='Monday',
                             schedule_mode='group', calendar_policy=None)
        self.authored = [dict(id=f'W{n}', module_catalogue_id='M1', week_number=n,
                              title=f'Week {n}', display_order=n, holiday_note_enabled=False,
                              holiday_note='') for n in range(1, 11)]
        self.components, self.details, self.register, self.markers = [], [], [], []
        for n in range(1, 11):
            for suffix, kind in [('A', 'live_session'), ('B', 'live_session'),
                                 ('R1', 'reading'), ('R2', 'reading'), ('R3', 'reading')]:
                self.add_component(f'C{n}-{suffix}', f'W{n}', kind)
            for offset, suffix, attendance in [(0, 'A', 'present'), (2, 'B', 'absent')]:
                start = datetime(2026, 11, 23, 10) + timedelta(weeks=n-1, days=offset)
                occurrence = f'O{n}-{suffix}'
                self.register.append(dict(module_catalogue_id='M1', session_id=occurrence,
                    occurrence_id=occurrence, scheduled_start=start, scheduled_end=start+timedelta(hours=2),
                    session_title=f'Session {n}{suffix}', attendance_status=attendance if n == 1 else 'unmarked',
                    join_url=f'https://example.test/{occurrence}', status='scheduled'))
                self.markers.append(dict(module_catalogue_id='M1', module_id='M1',
                    module_title=f'Session {n}{suffix}', session_id=f'SERIES-{suffix}',
                    occurrence_id=occurrence, start_datetime=start, scheduled_start=start,
                    scheduled_end=start+timedelta(hours=2), duration_minutes=120,
                    series_join_url=None, join_url=f'https://example.test/{occurrence}',
                    series_status='scheduled', status='scheduled', day=start.date(),
                    start=start, finish=start+timedelta(hours=2), attended=(suffix == 'A') if n == 1 else None))
        self.add_component('C1-extra1', 'W1', 'reading')
        self.add_component('C1-extra2', 'W1', 'reading')
        self.credits = [dict(moduleId='M1', componentId='C1-A', occurrenceId='O1-A',
                             sessionDate='2026-11-23', hours=2, verifiedSeconds=7200)]
        self.records = [dict(module_ref='M1', component_ref='retained-live-card', accepted=True,
                             actual_seconds=7200, actual_basis='live_attendance_credit',
                             attendance_occurrence_id='O1-A'),
                        dict(module_ref='M1', component_ref='C1-R1', accepted=True, actual_seconds=1800)]
        self.holidays = []
        self.cursor = MagicMock()
        connection = MagicMock()
        connection.cursor.return_value.__enter__.return_value = self.cursor
        self.source = SimpleNamespace(pk=101, email='learner@example.test', programme='Synthetic programme',
                                      learner_type='commercial', _canonical_profile={'id': 17})
        self.profile = MagicMock(pk=17, id=17, enrolment_id=101)
        progress = self.profile.progress_entries.filter.return_value
        progress.filter.return_value = progress
        progress.values.return_value = [dict(kind='component', component_ref='C1-R1', quiz_ref=None,
                                             passed=None, submitted_at=None)]
        self.enterContext(patch.object(weekly_learning, 'connections', {'enrolment': connection}))
        self.enterContext(patch('learner_api.training_plan_dashboard.rows', side_effect=self.rows))
        self.enterContext(patch('learner_api.weekly_calendar.cohort_holidays',
                                side_effect=lambda ids: {'COHORT1': self.holidays}))
        self.enterContext(patch('learner_api.learning_plan._effective_plan_ids', return_value=['M1']))
        self.enterContext(patch('learner_api.canonical_learning.require_profile', return_value={'id': 17}))
        self.enterContext(patch('learner_api.canonical_learning.curriculum_module_ids_for', return_value=[]))
        self.enterContext(patch('learner_api.canonical_learning.weekly_hour_records', side_effect=lambda owner: self.records))
        self.enterContext(patch.object(weekly_learning, 'read_weekly_live_evidence',
                                      side_effect=lambda *args: (self.register, self.credits)))
        self.enterContext(patch.object(dashboard_weekly, 'learner_profile_for_source', return_value=self.profile))
        self.enterContext(patch.object(dashboard_weekly, '_resolve_from_master', side_effect=self.routing))
        self.enterContext(patch.object(dashboard_weekly, '_apply_programme_assignment_template', side_effect=lambda rows, programme: rows))
        self.enterContext(patch.object(dashboard_weekly, 'reflection_ksbs', return_value={}))
        self.enterContext(patch.object(dashboard_weekly, 'recorded_ksbs', return_value={}))
        clock = self.enterContext(patch.object(weekly_learning, 'datetime', wraps=datetime))
        clock.now.return_value = datetime(2026, 12, 3, 12, tzinfo=timezone.utc)

    def add_component(self, identifier, week, kind):
        self.components.append(dict(id=identifier, week_id=week, module_catalogue_id='M1',
                                    type=kind, quiz_id=None, is_quiz=False, has_content=True))
        self.details.append(dict(id=identifier, title=identifier, type=kind,
                                 expected_otjh=2 if kind == 'live_session' else .5,
                                 ksb_mappings=[], fallback_ksb_mappings=[], duration_minutes=None,
                                 quiz_title=None, quiz_duration=None, quiz_time_unit=None,
                                 linked_quiz_id=None, resolved_quiz_id=None, quiz_questions=None))

    def rows(self, cursor):
        sql, params = cursor.execute.call_args.args
        if 'FROM curriculum.modules m LEFT JOIN' in sql:
            return [{**self.module, **(self.calendar if 'AS week_boundary_mode' in sql else {})}]
        if 'FROM curriculum.weeks WHERE' in sql:
            return deepcopy(self.authored)
        if 'SELECT c.id,c.week_id' in sql:
            return [dict(c) for c in self.components if len(params) == 1 or c['week_id'] == params[1]]
        if 'WITH markers AS' in sql:
            return deepcopy(self.markers)
        if 'SELECT c.id,c.title' in sql:
            return [dict(row) for row in self.details if row['id'] in params[0]]
        raise AssertionError(f'Unexpected Weekly query: {sql[:100]}')

    def routing(self, *args, **kwargs):
        return [], [], [dict(componentId=c['id'], type=c['type'], hasReadingContent=True)
                        for c in self.components if c['week_id'] in kwargs['week_ids']]

    def student(self, number=1, *, detail=False, reading=False, navigation=False):
        return dashboard_weekly.read_dashboard_weekly(self.source, 101, module_id='M1',
            week_id=f"{'reading' if reading else 'slot'}:M1:{number}" if detail else None,
            prefer_current=False, module_navigation=navigation)

    def test_student_has_ten_calendar_weeks_with_both_sessions(self):
        result = self.student()
        self.assertEqual(len(result['weeks']), 10)
        self.assertEqual([(w['weekNumber'], w['weekId']) for w in result['weeks']],
                         [(n, f'W{n}') for n in range(1, 11)])
        self.assertEqual((result['weeks'][3]['startDate'], result['weeks'][3]['endDate']),
                         ('2026-12-14', '2026-12-20'))
        self.assertEqual(result['weeks'][-1]['endDate'], '2027-01-31')
        self.assertEqual([s['id'] for s in result['selectedWeek']['liveSessions']], ['O2-A', 'O2-B'])

    def test_selected_week_keeps_each_attendance_link_and_actual_hour_once(self):
        before = deepcopy((self.records, self.register, self.credits))
        result = self.student(1, detail=True)
        selected = result['selectedWeek']
        sessions = selected['liveSessions']
        self.assertEqual([(s['id'], s['attendance'], s['joinUrl']) for s in sessions], [
            ('O1-A', 'present', 'https://example.test/O1-A'),
            ('O1-B', 'absent', 'https://example.test/O1-B')])
        self.assertEqual(selected['liveSession'], sessions[0])
        self.assertEqual(selected['summary']['otjhHours'], 2.5)
        self.assertEqual(len(selected['activities']), 7)
        self.assertEqual((self.records, self.register, self.credits), before)

    def test_all_52_activity_identities_survive_without_duplication(self):
        ids = [a['id'] for number in range(1, 11)
               for a in self.student(number, detail=True)['selectedWeek']['activities']]
        self.assertEqual(len(ids), 52)
        self.assertEqual(set(ids), {c['id'] for c in self.components})

    def test_calendar_columns_are_loaded_and_detail_sessions_use_the_entire_week(self):
        self.student(1, detail=True)
        queries = [call.args for call in self.cursor.execute.call_args_list]
        self.assertIn('AS week_boundary_mode', queries[0][0])
        self.assertIn('AS week_starts_on', queries[0][0])
        self.assertIn('AS schedule_mode', queries[0][0])
        marker_sql, params = next((sql, params) for sql, params in queries if 'WITH markers AS' in sql)
        self.assertIn('2026-11-29', params)
        self.assertIn('BETWEEN', marker_sql)

    def test_coach_reader_retains_its_existing_delivery_slot_contract(self):
        result = weekly_learning.read_weekly_learning(SimpleNamespace(source=self.source, profile=self.profile), 'M1:1')
        self.assertEqual(len(result['weeks']), 20)
        self.assertNotIn('liveSessions', result['selectedWeek'])
        self.assertEqual(result['weeks'][1]['weekId'], 'W2')

    def test_noncalendar_student_modules_retain_the_delivery_slot_contract(self):
        self.calendar['week_boundary_mode'] = None
        for kind in ('commercial', 'apprenticeship'):
            with self.subTest(kind=kind):
                self.source.learner_type = kind
                result = self.student()
                self.assertEqual(len(result['weeks']), 20)
                self.assertNotIn('liveSessions', result['selectedWeek'])
                self.assertEqual(result['weeks'][1]['weekId'], 'W2')

    def test_holiday_week_keeps_authored_reading_and_does_not_shift_following_weeks(self):
        self.holidays = [dict(id='england-and-wales:2026-12-28', source='gov.uk',
            label='Synthetic bank holiday', startDate='2026-12-28', endDate='2026-12-28')]
        self.authored[5].update(holiday_note_enabled=True, holiday_note='Independent study')
        self.register = [r for r in self.register if not r['session_id'].startswith('O6-')]
        self.markers = [r for r in self.markers if not r['occurrence_id'].startswith('O6-')]
        result = self.student(6, detail=True, reading=True)
        week = next(w for w in result['weeks'] if w['id'] == 'M1:6')
        self.assertEqual((week['kind'], week['weekId'], week['sessionCount']), ('reading-week', 'W6', 0))
        self.assertEqual(week['holidayNote'], 'Independent study')
        self.assertEqual(result['selectedWeek']['liveSessions'], [])
        self.assertEqual({a['id'] for a in result['selectedWeek']['activities']},
                         {c['id'] for c in self.components if c['week_id'] == 'W6'})
        navigation = self.student()['weeks']
        self.assertEqual(navigation[6]['startDate'], '2027-01-04')
        self.assertEqual(len(navigation), 10)

    def test_all_occurrences_on_the_same_day_keep_their_identity_without_duplicates(self):
        self.register[1].update(scheduled_start=self.register[0]['scheduled_start']+timedelta(hours=3),
                                scheduled_end=self.register[0]['scheduled_end']+timedelta(hours=3))
        self.register += [deepcopy(self.register[0]),
                          {**self.register[0], 'module_catalogue_id': 'UNASSIGNED', 'session_id': 'FOREIGN'}]
        result = self.student(1, detail=True)
        self.assertEqual([s['id'] for s in result['selectedWeek']['liveSessions']], ['O1-A', 'O1-B'])
        self.assertEqual(result['weeks'][0]['sessionCount'], 2)
        self.assertEqual(result['selectedWeek']['summary']['otjhHours'], 2.5)

    def move_occurrence(self, identity, start):
        for row in self.register:
            if row['session_id'] == identity:
                row.update(scheduled_start=start, scheduled_end=start+timedelta(hours=2))
        for row in self.markers:
            if row['occurrence_id'] == identity:
                row.update(start_datetime=start, scheduled_start=start, start=start, day=start.date(),
                           scheduled_end=start+timedelta(hours=2), finish=start+timedelta(hours=2))

    def test_rescheduled_occurrence_retains_authored_content_credit_and_link(self):
        self.module['session_overrides'] = {
            '2': dict(date='2026-11-30', startTime='08:00', endTime='10:00', durationMinutes=120),
            '3': dict(date='2026-12-01', startTime='10:00', endTime='12:00', durationMinutes=120)}
        self.move_occurrence('O1-B', datetime(2026, 11, 30, 8))
        self.move_occurrence('O2-A', datetime(2026, 12, 1, 10))
        self.credits[0].update(componentId='C1-B', occurrenceId='O1-B', sessionDate='2026-11-30')
        self.records[0]['attendance_occurrence_id'] = 'O1-B'
        before = deepcopy((self.records, self.credits))
        first, second = self.student(1, detail=True), self.student(2, detail=True)
        self.assertEqual(first['weeks'][0]['endDate'], '2026-11-29')
        self.assertEqual([(s['id'], s['date']) for s in first['selectedWeek']['liveSessions']],
                         [('O1-A', '2026-11-23'), ('O1-B', '2026-11-30')])
        self.assertEqual([s['id'] for s in second['selectedWeek']['liveSessions']], ['O2-A', 'O2-B'])
        self.assertEqual(first['selectedWeek']['summary']['otjhHours'], 2.5)
        self.assertEqual(second['selectedWeek']['summary']['otjhHours'], 0)
        self.assertEqual((self.records, self.credits), before)

    def test_module_picker_uses_the_same_calendar_weeks_for_both_learner_types(self):
        for kind in ('commercial', 'apprenticeship'):
            with self.subTest(kind=kind), patch('learner_api.attendance_lectures.read_native_occurrences',
                                                side_effect=lambda *args, **kwargs: self.register):
                self.source.learner_type = kind
                result = self.student(navigation=True)
                self.assertEqual(len(result['weeks']), 10)
                self.assertEqual(result['selectedWeek']['weekId'], 'M1:2')
                self.assertEqual(result['weeks'][0]['sessionCount'], 2)


class CalendarWeekRowsTests(SimpleTestCase):
    def test_calendar_windows_are_not_split_by_their_delivery_dates(self):
        plan = build_study_week_plan(date(2026, 11, 23), 10, {0, 2}, {}, 'Monday', date(2027, 1, 31))
        module = dict(id='M1', title='Synthetic module', curriculumSlots=plan['slots'],
                      studyWeeks=[{**w, 'weekId': f"W{w['weekNumber']}", 'weekTitle': f"Week {w['weekNumber']}",
                                   'type': 'live-session'} for w in plan['weeks']])
        rows = weekly_learning.week_rows([module], '2026-12-03')
        self.assertEqual(len(rows), 10)
        self.assertEqual((rows[3]['startDate'], rows[3]['endDate']), ('2026-12-14', '2026-12-20'))
        self.assertEqual([r['slotNumber'] for r in rows], list(range(1, 11)))

    def test_partial_opening_empty_week_and_custom_week_boundary_follow_the_planner(self):
        from learner_api.training_plan_dashboard import attach_curriculum_slots
        module = dict(id='M1', title='Synthetic', start_date=date(2026, 11, 27), end_date=date(2026, 12, 10),
                      weeks_number=2, sessions_number=4, week_boundary_mode='calendar',
                      week_starts_on='Friday', schedule_mode='group', session_week_day='Monday, Wednesday')
        by_id = {'M1': {'id': 'M1', 'title': 'Synthetic'}}
        attach_curriculum_slots([module], by_id, {'M1': 2}, strict=True,
                                holiday_loader=lambda ids: {}, include_study_weeks=True)
        rows = weekly_learning.week_rows(list(by_id.values()), '2026-12-03')
        self.assertEqual([(r['startDate'], r['endDate']) for r in rows],
                         [('2026-11-27', '2026-12-03'), ('2026-12-04', '2026-12-10')])
        module.update(start_date=date(2026, 11, 29), week_starts_on='Monday', end_date=date(2026, 12, 6))
        attach_curriculum_slots([module], by_id, {'M1': 2}, strict=True,
                                holiday_loader=lambda ids: {}, include_study_weeks=True)
        rows = weekly_learning.week_rows(list(by_id.values()), '2026-11-29')
        self.assertEqual((rows[0]['startDate'], rows[0]['endDate']), ('2026-11-29', '2026-11-29'))
        self.assertEqual(by_id['M1']['studyWeeks'][0]['deliveryDates'], [])
        self.assertEqual(len(rows), 2)
