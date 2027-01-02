"""Regression coverage for recurring lectures left in a closed curriculum week."""
from datetime import date, datetime, timedelta, timezone
from functools import partial
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from . import absence_reports, attendance_lectures, holiday_attendance


class HolidayAttendanceTests(SimpleTestCase):
    def setUp(self):
        self.enterContext(patch.object(attendance_lectures.timezone, 'now',
                                      return_value=datetime(2026, 12, 31, 12, tzinfo=timezone.utc)))
        self.module = {
            'module_catalogue_id': 'module-a', 'cohort_id': 'cohort-a', 'start_date': '2026-12-15',
            'end_date': '2027-01-05', 'weeks_number': 4, 'sessions_number': 4, 'session_week_day': 'Tuesday',
        }
        self.cohort = {'start_date': '2026-12-01', 'excluded_holiday_ids': []}
        self.weeks = [
            {'id': f'week-{n}', 'week_number': n, 'components': []} for n in range(1, 5)
        ]
        self.holidays = [
            {'id': f'england-and-wales:{day}', 'title': label, 'holiday_date': day, 'division': 'england-and-wales'}
            for day, label in [('2026-12-25', 'Christmas Day'), ('2026-12-28', 'Boxing Day'),
                               ('2027-01-01', 'New Year')]
        ]
        self.occurrences = [
            {'id': f'occ-{n}', 'live_session_id': 'series-a', 'session_number': n, 'timezone': 'GMT Standard Time',
             'scheduled_start': f'{day}T09:30:00+00:00'}
            for n, day in enumerate(['2026-12-15', '2026-12-22', '2026-12-29', '2027-01-05'], 1)
        ]
        self.source = SimpleNamespace(id=101, email='learner@example.invalid', username='Learner')

    def context(self, module=None, group=None):
        return self.occurrences, module or self.module, group or {}, self.cohort, self.weeks, self.holidays

    def excluded(self, module=None, group=None):
        return holiday_attendance._excluded_occurrences(*self.context(module, group))

    def live(self, index, **settings):
        self.weeks[index]['components'].append({'type': 'live_session', 'settings': settings})

    def schedule(self):
        raw = []
        for occurrence in self.occurrences:
            start = datetime.fromisoformat(occurrence['scheduled_start'])
            raw.append({
                'session_id': occurrence['id'], 'occurrence_id': occurrence['id'], 'updated_at': start,
                'scheduled_start': start, 'scheduled_end': start + timedelta(hours=2),
                'module_catalogue_id': 'module-a', 'module_title': 'Synthetic module',
                'occurrence_status': 'scheduled', 'live_session_status': 'active',
                'live_session_id': 'series-a', 'session_number': occurrence['session_number'],
            })
        return attendance_lectures.normalize_native_occurrences(self.source, raw)

    def test_holiday_weeks_are_excluded_in_both_week_modes(self):
        expected = {('module-a', 'occ-2'), ('module-a', 'occ-3')}
        self.assertEqual(self.excluded(), expected)
        calendar = {**self.module, 'week_boundary_mode': 'calendar', 'week_starts_on': 'Monday'}
        self.assertEqual(self.excluded(calendar), expected)

    def test_honours_cohort_exclusions_and_the_group_delivery_day(self):
        self.cohort['excluded_holiday_ids'] = ['england-and-wales:2026-12-25']
        self.assertEqual(self.excluded(), {('module-a', 'occ-3')})
        self.assertEqual(self.excluded(group={'session_week_day': 'Wednesday'}), set())

    def test_live_activity_or_moved_booking_protects_the_occurrence(self):
        self.live(1, readingWeekApproval='stored-decision', sessionDate='2026-12-22')
        # The occurrence can be owned by a card in another authored week.
        self.live(3, legacySettings={'teamsOccurrenceId': 'occ-3'})
        self.assertEqual(self.excluded(), set())

    def test_ambiguous_week_or_missing_calendar_keeps_rows(self):
        self.weeks[:] = []
        self.assertEqual(self.excluded(), set())

    def test_shared_occurrence_is_filtered_only_for_the_closed_module(self):
        holiday_row = {**self.schedule()[1], 'attendance_status': 'in_progress'}
        shared = {**holiday_row, 'module_catalogue_id': 'module-b',
                  'occurrence_id': 'occ-2:module-b', 'native_occurrence_id': 'occ-2',
                  'attendance_source_occurrence_id': 'occ-2'}
        open_module = {**self.module, 'module_catalogue_id': 'module-b',
                       'calendar_policy': {'country': 'GB', 'observePublicHolidays': False}}
        with patch.object(holiday_attendance, 'connections') as connections:
            cursor = connections['enrolment'].cursor.return_value.__enter__.return_value
            cursor.fetchall.return_value = [self.context(), self.context(open_module)]
            self.assertEqual(holiday_attendance.exclude_holiday_occurrences([holiday_row, shared]), [shared])
            cursor.execute.assert_called_once_with(
                holiday_attendance.HOLIDAY_CONTEXT_SQL, [['module-a', 'module-b'], ['occ-2', 'occ-2']],
            )

    def test_saved_or_replacement_evidence_short_circuits_holiday_read(self):
        row = self.schedule()[1]
        evidence = [
            {**row, 'attendance_report_id': 'report'},
            {**row, 'effective_attendance': 0},
            {**row, 'attendance_confirmed': True},
            {**row, 'catchup_completed': True},
            {**row, 'attendance_source_occurrence_id': 'replacement'},
            {**row, 'has_legacy_register_entry': True},
        ]
        with patch.object(holiday_attendance, '_read_holiday_exclusions') as read:
            self.assertEqual(holiday_attendance.exclude_holiday_occurrences(evidence), evidence)
            read.assert_not_called()

    def test_register_and_report_absence_apply_the_same_exclusion(self):
        schedule = self.schedule()
        fetches = {
            'combined_attendance_rows': [],
            'read_native_occurrences': schedule,
            '_completed_catchup_occurrences': set(),
        }
        for reader, value in fetches.items():
            self.enterContext(patch.object(attendance_lectures, reader, return_value=value))
        for module, method in (
            ('shared_teams_attendance', 'apply_shared_attendance'),
            ('parallel_attendance', 'apply_parallel_attendance'),
            ('recorded_attendance', 'apply_recorded_attendance'),
        ):
            self.enterContext(patch(f'learner_api.{module}.{method}', side_effect=lambda rows, *a, **kw: rows))
        self.enterContext(patch('learner_api.attendance_confirmation.read_confirmations', return_value={}))
        self.enterContext(patch.object(attendance_lectures, '_apply_coach_source_adjustments',
                                      side_effect=lambda rows, profile_id: rows))
        cursor = MagicMock()
        cursor.fetchall.return_value = [self.context()]
        connections = {'enrolment': MagicMock()}
        connections['enrolment'].cursor.return_value.__enter__.return_value = cursor
        self.enterContext(patch.object(holiday_attendance, 'connections', connections))
        register = partial(attendance_lectures.lecture_register, learner_profile_id=101)
        self.enterContext(patch.object(absence_reports, 'lecture_register', register))

        projected = register(self.source)
        self.assertEqual([row['occurrence_id'] for row in projected], ['occ-1', 'occ-4'])
        self.assertEqual(attendance_lectures.lecture_totals(
            attendance_lectures.build_lectures(projected, {}, [], [], 'commercial', 101),
        )['total'], 2)
        holiday = schedule[1]
        self.assertIsNone(absence_reports._resolve_absent_attendance(
            self.source, 101, 'teams:occ-2', holiday['session_title'], date(2026, 12, 22), None,
        ))
        neighbour = schedule[0]
        self.assertIsNotNone(absence_reports._resolve_absent_attendance(
            self.source, 101, 'teams:occ-1', neighbour['session_title'], date(2026, 12, 15), None,
        ))
