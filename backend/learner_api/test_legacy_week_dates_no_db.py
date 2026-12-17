"""Legacy section dates enrich week display without rewriting activity dates."""
from copy import deepcopy
from unittest.mock import MagicMock, patch
from django.test import SimpleTestCase
from .builder_activity_dates import delivery_week, read_builder_activity_dates


class LegacyWeekDatesTests(SimpleTestCase):
    def test_one_distinct_activity_title_day_only_for_imported_sessions(self):
        def start(heading, *titles, source='mba-legacy'):
            week = {'id': 'W', 'title': heading, 'components': [
                {'type': 'video', 'title': t, 'settings': {}} for t in titles]}
            return delivery_week('M', week, source_type=source)['start']

        first = 'Part 1 17/02/2025'
        for heading in ('L2: Scope', 'W01-S01', 'Revision and Practice Questions'):
            self.assertEqual(start(heading, first, 'Part 2 17/02/25', 'Notes'), '2025-02-17')
            self.assertIsNone(start(heading, first, 'Part 2 18/02/25'))
            self.assertIsNone(start(heading, first, '17/02/25 and 18/02/25'))
            self.assertIsNone(start(heading, first, source='module_authoring'))
        for heading in ('Exam Materials', 'L2: 17/02/25 and 18/02/25', 'L2: 17 February'):
            self.assertIsNone(start(heading, first))

    def test_close_imported_sessions_bound_windows_without_dating_other_activities(self):
        metadata = {'schedule_modules': {'M': {'module_catalogue_id': 'M', 'source_type': 'mba-legacy',
                                              'start_date': None}},
                    'weeks': [('A', 'M', 'W01-S01', 1, 0), ('B', 'M', 'W01-S02', 2, 1)],
                    'schedule_components': [('1', 'M', 'A', 'Part 1 17/02/25', 'video', {}),
                                            ('2', 'M', 'A', 'Notes', 'reading', {}),
                                            ('3', 'M', 'B', 'Part 2 20/02/25', 'video', {})]}
        with patch('learner_api.weekly_calendar.prepare_weekly_calendars', side_effect=list), \
             patch('curriculum_api.delivery_calendar.project_module_session_plan_to_weeks'):
            dates = read_builder_activity_dates(MagicMock(), ['M'], resolved_metadata=metadata)
        self.assertEqual(dates['1']['date'], '2025-02-17')
        self.assertIsNone(dates['2']['date'])
        self.assertEqual(dates['2']['delivery_week']['end'], '2025-02-19')
        self.assertEqual(dates['3']['delivery_week']['start'], '2025-02-20')

    def test_complete_section_date_is_legacy_only_and_does_not_mutate_input(self):
        week = {'id': 'W', 'title': 'Lecture 16/12/2026', 'components': []}
        before = deepcopy(week)
        self.assertIsNone(delivery_week('M', week)['start'])
        self.assertIsNone(delivery_week('M', week, source_type='module_authoring')['start'])
        self.assertEqual(delivery_week('M', week, source_type='mba-legacy'),
            {'id': 'W', 'module_id': 'M', 'start': '2026-12-16', 'end': '2026-12-22', 'month': '2026-12'})
        self.assertEqual(week, before)

    def test_backslash_date_in_imported_heading_requires_one_valid_full_date(self):
        def start(title):
            return delivery_week('M', {'id': 'W', 'title': title, 'components': []},
                                 source_type='mba-legacy')['start']

        self.assertEqual(start(r'Lecture 25\3\2026'), '2026-03-25')
        for title in (r'Lecture 25\3', r'Lecture 25\3\26', r'Lecture 31\2\2026',
                      r'Lecture 25\3\2026 and 28/3/2026'):
            with self.subTest(title=title):
                self.assertIsNone(start(title))

    def test_partial_conflicting_and_general_materials_dates_are_not_invented(self):
        for title in ('Lecture 16 December', 'Lecture 16/12/2026 and 23/12/2026',
                      'Week 00 – Main Module Materials', 'Introduction', ''):
            with self.subTest(title=title):
                self.assertIsNone(delivery_week('M', {'id': 'W', 'title': title,
                    'components': [{'type': 'reading', 'title': 'Activity 16/12/2026',
                                    'settings': {'createdAt': '2026-12-16'}}]}, source_type='mba-legacy')['start'])

    def test_planned_and_booked_dates_keep_precedence_over_section_title(self):
        week = {'id': 'W', 'title': 'Lecture 16/12/2026', 'sessionDate': '2026-12-18', 'components': []}
        self.assertEqual(delivery_week('M', week, source_type='mba-legacy')['start'], '2026-12-18')
        week['components'] = [{'type': 'live-session', 'title': 'Live', 'settings':
            {'sessionDateTimeUtc': '2026-10-01T23:30:00Z'}}]
        self.assertEqual(delivery_week('M', week, source_type='mba-legacy')['start'], '2026-10-02')
        week.update(studyWeekStartDate='2026-12-14', studyWeekEndDate='2026-12-20')
        self.assertEqual(delivery_week('M', week, source_type='mba-legacy')['end'], '2026-12-20')

    def test_full_reader_preserves_activity_dates_and_bounds_adjacent_week_windows(self):
        metadata = {'schedule_modules': {'M': {'module_catalogue_id': 'M', 'source_type': 'mba-legacy',
                                              'start_date': None}},
            'weeks': [('W1', 'M', 'Lecture 16/12/2026', 1, 0),
                      ('W2', 'M', 'Lecture 18/12/2026', 2, 1),
                      ('EMPTY', 'M', 'Lecture 25/12/2026', 3, 2),
                      ('INTRO', 'M', 'Introduction', 4, 3)],
            'schedule_components': [('C', 'M', 'W1', 'Reading 17/12/2026', 'reading', {})]}
        before = deepcopy(metadata)
        windows = {}
        cursor = MagicMock()
        cursor.execute.side_effect = AssertionError('Unexpected SQL')
        with patch('learner_api.weekly_calendar.prepare_weekly_calendars', side_effect=lambda rows: list(rows)), \
             patch('curriculum_api.delivery_calendar.project_module_session_plan_to_weeks'):
            dates = read_builder_activity_dates(cursor, ['M'], resolved_metadata=metadata, week_windows=windows)
        self.assertEqual(metadata, before)
        self.assertEqual(dates['C']['date'], '2026-12-17')
        self.assertEqual(dates['C']['delivery_week']['start'], '2026-12-16')
        self.assertEqual(dates['C']['delivery_week']['end'], '2026-12-17')
        self.assertEqual(windows[('M', 'EMPTY')]['start'], '2026-12-25')
        self.assertIsNone(windows[('M', 'INTRO')]['start'])
        self.assertEqual(len(windows), 4)
