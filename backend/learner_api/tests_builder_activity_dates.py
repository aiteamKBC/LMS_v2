"""Database-free checks for native My Learning month/week placement."""

from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from .builder_activity_dates import read_builder_activity_dates
from .calendar_3d2_test_support import prepared_modules


class BuilderActivityDatesTests(SimpleTestCase):
    def test_marketing_active_week_11_matches_december_16_and_preserves_special_weeks(self):
        # Same active topology and delivery dates observed read-only on Dev;
        # synthetic identities, with no learner records or external services.
        weeks = [(f'W{i}', 'Masterclass' if i == 1 else 'Reading Week' if i in (12, 13)
                  else f'Lecture {i}') for i in range(1, 18)]
        windows = {}
        self.read(weeks, [('LIVE', 'W11', 'Lecture', 'live_session', {'sessionDate': '2026-12-16'})],
                  start='2026-10-07', days='Wednesday', sessions=17, week_windows=windows)
        self.assertEqual(len(windows), 17)
        self.assertEqual(windows[('MOD-1', 'W11')]['start'], '2026-12-16')
        self.assertIn(('MOD-1', 'W1'), windows)
        self.assertIn(('MOD-1', 'W12'), windows)
        self.assertIn(('MOD-1', 'W13'), windows)

    def read(self, weeks, components, *, start='2026-10-05', sessions=None,
             days='Monday', holidays=None, week_windows=None):
        self.cursor = MagicMock()
        self.cursor.fetchall.side_effect = [
            [('MOD-1', start, sessions or len(weeks), days, '10:00', '11:00', 'COHORT-1')],
            [(week_id, 'MOD-1', title) for week_id, title in weeks],
            [(component_id, 'MOD-1', week_id, title, kind, settings)
             for component_id, week_id, title, kind, settings in components],
        ]
        with patch('learner_api.weekly_calendar.prepare_weekly_calendars',
                   side_effect=lambda rows:prepared_modules(rows, holidays or [])) as read_holidays, \
             patch('curriculum_api.views.ensure_module_authoring_tables') as ensure_tables:
            result = read_builder_activity_dates(self.cursor, ['MOD-1'], week_windows=week_windows)
        read_holidays.assert_called_once()
        self.assertEqual([r['module_catalogue_id'] for r in read_holidays.call_args.args[0]], ['MOD-1'])
        ensure_tables.assert_not_called()
        return result

    def test_component_visibility_query_qualifies_the_column_not_coalesce(self):
        self.read([('W1', 'Week 1')], [
            ('READING', 'W1', 'Reading', 'reading', {}),
        ])
        query = next(call.args[0] for call in self.cursor.execute.call_args_list
                     if 'FROM curriculum.components c' in call.args[0])
        # c.COALESCE is a schema-qualified function, so PostgreSQL raises
        # InvalidSchemaName and both My Learning and the overview return 503.
        self.assertNotRegex(query, r'(?i)\bc\s*\.\s*coalesce\s*\(')
        # The shared rule qualifies the column by the caller's alias; the
        # canonical schema has no module deletion marker to consult.
        self.assertIn("(lower(btrim(coalesce(c.status, ''))) <> 'inactive')", query)
        self.assertNotIn('c.deleted_at', query)
        self.assertNotIn('deleted_via_parent', query)

    def test_all_345_components_follow_the_full_future_plan(self):
        weeks = [(f'W{i}', f'Week {i + 1}') for i in range(23)]
        kinds = ['reading', 'video', 'podcast', 'quiz', 'assignment']
        components = [(f'C{i}-{j}', week_id, f'Activity {j + 1}', kinds[j % 5], {})
                      for i, (week_id, _) in enumerate(weeks) for j in range(15)]
        dates = self.read(weeks, components)
        self.assertEqual(len(dates), 345)
        self.assertEqual(dates['C0-0']['date'], '2026-10-05')
        self.assertEqual(dates['C22-14']['date'], '2027-03-08')
        self.assertEqual({schedule['month'] for schedule in dates.values()},
                         {'2026-10', '2026-11', '2026-12', '2027-01', '2027-02', '2027-03'})
        self.assertTrue(all(not schedule['date_needs_review'] for schedule in dates.values()))
        for call in self.cursor.execute.call_args_list:
            self.assertNotIn('created_at', call.args[0])
            self.assertEqual(call.args[1], [['MOD-1']])

    def test_content_only_and_empty_weeks_consume_all_delivery_days(self):
        windows = {}
        weeks = [(f'W{i}', f'Week {i + 1}') for i in range(10)]
        dates = self.read(weeks, [
            ('LIVE-1', 'W0', 'First session', 'live_session', {}),
            ('LIVE-2', 'W0', 'Second session', 'live_session', {}),
            ('READING', 'W1', 'Reading', 'reading', {}),
            ('QUIZ', 'W9', 'Final quiz', 'quiz', {}),
        ], days='Monday,Friday', sessions=20, week_windows=windows)
        self.assertEqual(dates['LIVE-1']['date'], '2026-10-05')
        self.assertEqual(dates['LIVE-2']['date'], '2026-10-09')
        self.assertEqual(dates['READING']['date'], '2026-10-12')
        self.assertEqual(dates['QUIZ']['date'], '2026-12-07')
        self.assertEqual(len(windows), 10)
        self.assertEqual(windows[('MOD-1', 'W2')]['start'], '2026-10-19')
        self.assertEqual(windows[('MOD-1', 'W2')]['end'], '2026-10-25')

    def test_authored_weeks_beyond_the_stored_session_count_keep_their_dates(self):
        weeks = [(f'W{i}', f'Week {i + 1}') for i in range(32)]
        dates = self.read(weeks, [
            (f'C{i}', week_id, 'Reading', 'reading', {}) for i, (week_id, _) in enumerate(weeks)
        ], sessions=16, days='Thursday')
        self.assertEqual(len(dates), 32)
        self.assertEqual(dates['C0']['date'], '2026-10-08')
        self.assertEqual(dates['C31']['date'], '2027-05-13')

    def test_selected_holidays_preserve_authored_dates_and_month_boundaries(self):
        # The shared holiday planner flags closures without moving authored
        # weeks (tests_holiday_reading_weeks). Learner placement must agree.
        dates = self.read([('W1', 'Week 1'), ('W2', 'Week 2')], [
            ('READING', 'W1', 'Reading', 'reading', {}),
            ('ASSIGNMENT', 'W2', 'Assignment', 'assignment', {}),
        ], start='2026-10-26', holidays=[{'startDate': '2026-10-26', 'endDate': '2026-10-30'}])
        self.assertEqual(dates['READING']['date'], '2026-10-26')
        self.assertEqual(dates['READING']['month'], '2026-10')
        self.assertEqual(dates['ASSIGNMENT']['date'], '2026-11-02')
        self.assertEqual(dates['ASSIGNMENT']['month'], '2026-11')
        self.assertEqual(dates['ASSIGNMENT']['week_end'], '2026-11-08')

    def test_explicit_session_dates_win_over_titles_and_week_plan(self):
        dates = self.read([('W1', 'Lecture 05/10/26')], [
            ('LIVE', 'W1', 'Session 05/10/26', 'live_session', {'sessionDate': '2026-12-04'}),
            ('READING', 'W1', 'Reading', 'reading', {}),
        ])
        self.assertEqual(dates['LIVE']['date'], '2026-12-04')
        self.assertEqual(dates['LIVE']['date_source'], 'builder_session')
        self.assertEqual(dates['READING']['date'], '2026-10-05')
        self.assertEqual(dates['READING']['date_source'], 'builder_section_title')

    def test_utc_occurrence_uses_uk_calendar_day_at_month_boundary(self):
        for field in ('sessionDateTimeUtc', 'teamsStartDateTimeUtc'):
            with self.subTest(field=field):
                dates = self.read([('W1', 'Week 1')], [
                    ('LIVE', 'W1', 'Live session', 'live_session',
                     {field: '2026-09-30T23:30:00Z', 'sessionDate': '2026-09-30'}),
                ])
                self.assertEqual(dates['LIVE']['date'], '2026-10-01')
                self.assertEqual(dates['LIVE']['month'], '2026-10')

    def test_intro_dated_titles_and_ambiguous_titles_keep_their_placement(self):
        dates = self.read([('INTRO', 'Introduction'), ('W1', 'Week 1')], [
            ('WELCOME', 'INTRO', 'Welcome', 'reading', {}),
            ('DATED', 'W1', 'Workshop 04/12/26', 'live_session', {}),
            ('AMBIGUOUS', 'W1', 'Workshop 4 December', 'reading', {}),
        ])
        self.assertEqual(dates['WELCOME']['date_source'], 'introduction')
        self.assertIsNone(dates['WELCOME']['date'])
        self.assertEqual(dates['DATED']['date'], '2026-12-04')
        self.assertTrue(dates['AMBIGUOUS']['date_needs_review'])
        self.assertIsNone(dates['AMBIGUOUS']['date'])

    def test_no_schedule_stays_undated_and_deleted_weeks_do_not_reappear(self):
        dates = self.read([('W1', 'Week 1')], [
            ('READING', 'W1', 'Reading', 'reading', {}),
            ('REMOVED', 'DELETED-WEEK', 'Removed reading', 'reading', {}),
            ('MODULE-LIVE', None, 'Live session', 'live_session', {'sessionDate': '2026-12-04'}),
        ], start=None)
        self.assertEqual(dates['READING']['month'], 'undated')
        self.assertNotIn('REMOVED', dates)
        self.assertEqual(dates['MODULE-LIVE']['date'], '2026-12-04')

    def test_preloaded_components_give_the_same_dates_without_a_component_read(self):
        weeks = [('W1', 'Week 1'), ('W2', 'Week 2')]
        components = [('LIVE-1', 'W1', 'First session', 'live_session', {}),
                      ('READING', 'W2', 'Reading', 'reading', {}),
                      ('REMOVED', 'DELETED-WEEK', 'Removed reading', 'reading', {})]
        expected = self.read(weeks, components)
        cursor = MagicMock()
        cursor.fetchall.side_effect = [
            [('MOD-1', '2026-10-05', 2, 'Monday', '10:00', '11:00', 'COHORT-1')],
            [(week_id, 'MOD-1', title) for week_id, title in weeks],
        ]
        preloaded = [(component_id, 'MOD-1', week_id, title, kind, settings)
                     for component_id, week_id, title, kind, settings in components]
        # A component of a module the Builder does not list (e.g. deleted) is ignored.
        preloaded.append(('OTHER', 'MOD-DELETED', 'W1', 'Other', 'reading', {}))
        with patch('learner_api.weekly_calendar.prepare_weekly_calendars', side_effect=prepared_modules):
            result = read_builder_activity_dates(cursor, ['MOD-1'], components=preloaded)
        self.assertEqual(result, expected)
        self.assertEqual(cursor.execute.call_count, 2)
        self.assertFalse(any('curriculum.components' in call.args[0] for call in cursor.execute.call_args_list))

    def test_no_assigned_modules_does_not_read_curriculum(self):
        cursor = MagicMock()
        self.assertEqual(read_builder_activity_dates(cursor, []), {})
        cursor.execute.assert_not_called()

    def test_delivery_week_keeps_materials_with_the_confirmed_live_session_without_changing_due_dates(self):
        dates = self.read([('W5', 'Week 5')], [
            ('LIVE', 'W5', 'Live', 'live_session', {'sessionDate': '2026-10-30',
             'teamsLiveSessionId': 'SYNTHETIC-SERIES', 'teamsSessionNumber': 5}),
            ('DUE', 'W5', 'Assignment', 'assignment', {'sessionDate': '2026-11-02', 'dueTiming': 'end of week'}),
            ('RECORDING', 'W5', 'Recording', 'recording_placeholder', {}),
        ], start='2026-11-02')
        placement = {'id': 'W5', 'module_id': 'MOD-1', 'start': '2026-10-30',
                     'end': '2026-11-05', 'month': '2026-10'}
        self.assertTrue(all(schedule['delivery_week'] == placement for schedule in dates.values()))
        self.assertEqual(dates['DUE']['date'], '2026-11-02')
        self.assertEqual(dates['DUE']['month'], '2026-11')
        self.assertEqual(dates['DUE']['week_end'], '2026-11-08')
        self.assertEqual(dates['DUE']['due_timing'], 'end of week')
        self.assertEqual(dates['LIVE']['date'], '2026-10-30')

    def test_delivery_month_contains_five_fridays(self):
        weeks = [(f'W{i}', f'Week {i}') for i in range(1, 7)]
        dates = self.read(weeks, [
            (f'C{i}', week_id, 'Reading', 'reading', {}) for i, (week_id, _) in enumerate(weeks, 1)
        ], start='2026-10-02', days='Friday')
        self.assertEqual([value['delivery_week']['start'] for value in dates.values()],
                         ['2026-10-02', '2026-10-09', '2026-10-16', '2026-10-23', '2026-10-30', '2026-11-06'])
        self.assertEqual([value['delivery_week']['month'] for value in dates.values()],
                         ['2026-10'] * 5 + ['2026-11'])

    def test_additional_meeting_does_not_replace_the_primary_delivery_anchor(self):
        dates = self.read([('W1', 'Week 1')], [
            ('EXTRA', 'W1', 'Additional meeting', 'live_session', {'sessionDate': '2026-09-30',
             'extraTeamsMeetingUrl': 'https://example.invalid/extra'}),
            ('PRIMARY', 'W1', 'Primary live', 'live_session', {'sessionDate': '2026-10-30',
             'teamsLiveSessionId': 'SYNTHETIC-SERIES', 'teamsSessionNumber': 1}),
            ('READ', 'W1', 'Reading', 'reading', {}),
        ], start='2026-10-30', days='Friday')
        self.assertTrue(all(value['delivery_week']['start'] == '2026-10-30' for value in dates.values()))
        self.assertEqual(dates['EXTRA']['date'], '2026-09-30')

    def test_delivery_anchor_uses_uk_day_and_unscheduled_weeks_stay_undated(self):
        dates = self.read([('W1', 'Week 1')], [
            ('LIVE', 'W1', 'Live', 'live_session', {'sessionDateTimeUtc': '2026-09-30T23:30:00Z'}),
            ('READ', 'W1', 'Reading', 'reading', {}),
        ], start=None)
        self.assertEqual(dates['READ']['delivery_week']['start'], '2026-10-01')
        self.assertEqual(dates['READ']['delivery_week']['month'], '2026-10')
        undated = self.read([('W1', 'Week 1')], [('READ', 'W1', 'Reading', 'reading', {})], start=None)
        self.assertEqual(undated['READ']['delivery_week'],
                         {'id': 'W1', 'module_id': 'MOD-1', 'start': None, 'end': None, 'month': None})

    def test_delivery_week_stops_before_an_earlier_rescheduled_next_week(self):
        dates = self.read([('W1', 'Week 1'), ('W2', 'Week 2')], [
            ('FIRST', 'W1', 'First live', 'live_session', {'sessionDate': '2026-10-30',
             'teamsLiveSessionId': 'SYNTHETIC-SERIES', 'teamsSessionNumber': 1}),
            ('NEXT', 'W2', 'Next live', 'live_session', {'sessionDate': '2026-11-02',
             'teamsLiveSessionId': 'SYNTHETIC-SERIES', 'teamsSessionNumber': 2}),
        ], start='2026-10-30', days='Friday')
        self.assertEqual(dates['FIRST']['delivery_week']['end'], '2026-11-01')
        self.assertEqual(dates['NEXT']['delivery_week']['start'], '2026-11-02')
        self.assertEqual(dates['FIRST']['week_end'], '2026-11-01')

    def test_introduction_does_not_shorten_a_teaching_week(self):
        dates = self.read([('W1', 'Week 1'), ('INTRO', 'Introduction')], [
            ('LIVE', 'W1', 'Live', 'live_session', {'sessionDate': '2026-10-23',
             'teamsLiveSessionId': 'SYNTHETIC-SERIES', 'teamsSessionNumber': 1}),
            ('WELCOME', 'INTRO', 'Welcome', 'reading', {}),
        ], start='2026-10-23', days='Monday,Friday')
        self.assertEqual(dates['LIVE']['delivery_week']['end'], '2026-10-29')
        self.assertEqual(dates['WELCOME']['date_source'], 'introduction')
        self.assertIsNone(dates['WELCOME']['date'])
