"""Run directly: real clock/read functions with storage and planning test doubles.

No Django setup, imports of views, database connections or Graph transport.
"""
import ast
import copy
import importlib.util
import json
import logging
import re
import types
import unittest
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo
from config.time_zones import calendar_zone, local_clock_to_utc

ROOT = Path(__file__).parents[2]


def pure_module(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / f'{name}.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class SessionDeliveryClockTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.weekly = pure_module('weekly_schedule')
        cls.overrides = pure_module('session_overrides')
        names = {
            'clean_str', 'parse_int', 'parse_date', 'format_date', 'parse_graph_datetime',
            'parse_clock_minutes', 'clock_time_plus_minutes', 'teams_calendar_minute_key',
            'module_session_clock', 'module_live_session_clock', 'calendar_clock_to_utc_iso',
            'module_delivery_row', 'schedule_day_part', 'schedule_time_parts',
            'apply_module_session_plan_to_weeks', 'build_sessions_from_authoring_modules',
            'module_expected_teams_occurrence_keys', 'authoring_session_links_by_catalogue',
            'curriculum_module_session_plan',
            # The primary/additional date resolution both walks share.
            'module_week_delivery_slots', 'delivery_slots_by_catalogue',
            'resolved_live_session_date',
            'live_session_booked_on_module_calendar', 'module_has_booked_series', 'live_session_meeting_scope',
        }
        cls.names = names


    def setUp(self):
        network = patch('socket.socket', side_effect=AssertionError('Network forbidden'))
        network.start()
        self.addCleanup(network.stop)
        self.plan = {'sessions': [
            {'sessionNumber': 1, 'weekNumber': 1, 'date': '2026-10-23', 'day': 'Friday'},
            {'sessionNumber': 2, 'weekNumber': 2, 'date': '2026-10-30', 'day': 'Friday'},
        ]}
        self.module = {'module_catalogue_id': 'MOD-CLOCK', 'title': 'Synthetic module',
                       'group_id': 'GROUP-CLOCK', 'session_start_time': '09:00', 'session_end_time': '11:00'}
        self.weeks = [{'id': f'WEEK-{index}', 'components': [{
            'id': f'COMP-{index}', 'type': 'live-session', 'settings': {
                'sessionDate': session['date'], 'sessionTime': '12:00', 'durationMinutes': 60,
                'sessionPurpose': 'Keep outline', 'teamsRecording': 'record-transcribe',
            }}]} for index, session in enumerate(self.plan['sessions'])]
        self.n = {
            'calendar_zone': calendar_zone, 'local_clock_to_utc': local_clock_to_utc, 'datetime': datetime, 'date': date, 'timedelta': timedelta, 'timezone': timezone, 'ZoneInfo': ZoneInfo,
            're': re, 'defaultdict': defaultdict, 'logger': logging.getLogger('session-clock-test'),
            'module_weekly_schedule': self.weekly.module_weekly_schedule, 'override_clock': self.overrides.override_clock,
            'module_week_boundary_mode': self.weekly.module_week_boundary_mode,
            'DEFAULT_SESSION_START_TIME': '09:00', 'DEFAULT_SESSION_END_TIME': '10:00',
            'graph_timezone_iana': lambda _: 'Europe/London',
            'module_session_plan_for_weeks': Mock(side_effect=lambda *args, **kwargs: copy.deepcopy(self.plan)),
            'module_session_plan_for_count': Mock(side_effect=lambda *args, **kwargs: copy.deepcopy(self.plan)),
            'parse_json_value': lambda value, fallback: json.loads(value) if isinstance(value, str) else (value or fallback),
            'holiday_date_set': lambda holidays: {date.fromisoformat(item['date']) for item in holidays},
            'slugify': lambda value: value.lower().replace(' ', '-'), 'unique': lambda values: list(dict.fromkeys(values)),
            'active_week_rows': lambda rows: rows, 'active_component_rows': lambda rows: rows,
            'normalise_component_type': lambda value: value.replace('-', '_'),
            'component_builder_settings': lambda row: row['settings_json'],
            'AUTHORING_WEEKS_TABLE': 'weeks', 'AUTHORING_COMPONENTS_TABLE': 'components',
            'AUTHORING_MODULES_TABLE': 'modules', 'GROUPS_TABLE': 'groups',
            'hydrate_module_calendars': lambda rows: list(rows), 'csrf_exempt': lambda function: function,
            'resolve_stored_module_catalogue_id': lambda value: value,
            'JsonResponse': lambda payload: payload,
            'json_error': lambda *args, **kwargs: self.fail('Unexpected endpoint error'),
            'module_stored_week_count': lambda module: 2,
            'fetch_group_row': Mock(return_value={'session_start_time': '09:00', 'session_end_time': '11:00'}),
            'LIVE_SESSION_TYPE_SQL': "type = 'live_session'", 'authoring_fetch_all': self.fetch,
            'LIVE_SESSION_MEETING_SCOPE_KEY': 'teamsMeetingScope', 'LIVE_SESSION_MEETING_SCOPES': ('main', 'additional'),
        }
        from curriculum_api.meetings.tests.source_loader import load_current_functions
        load_current_functions(self.names, self.n)

    def fetch(self, table, *args, **kwargs):
        if table == 'groups':
            return [{'id': 'GROUP-CLOCK', 'session_start_time': '09:00', 'session_end_time': '11:00'}]
        if table == 'modules':
            return [self.module]
        if table == 'weeks':
            return [{'id': week['id'], 'module_catalogue_id': 'MOD-CLOCK'} for week in self.weeks]
        if table == 'components':
            return [{'week_id': week['id'], 'module_catalogue_id': 'MOD-CLOCK', 'id': component['id'],
                     'type': component['type'], 'settings_json': component['settings']}
                    for week in self.weeks for component in week['components']]
        self.fail('Unexpected storage access')

    def stamp(self, module=None, group=None):
        return self.n['apply_module_session_plan_to_weeks'](module or self.module, group, self.weeks, holidays=[])

    def test_general_materials_do_not_consume_the_first_delivery_week(self):
        for index, week in enumerate(self.weeks):
            week['components'][0]['settings'].update(teamsLiveSessionId='SERIES', teamsSessionNumber=index+1)
        self.weeks.insert(0, {'id': 'GENERAL', 'components': [{'id': 'READING', 'type': 'reading', 'settings': {}}]})
        booked = copy.deepcopy([w['components'] for w in self.weeks])
        weeks = self.stamp()
        self.assertEqual([w.get('sessionDate', '') for w in weeks], ['', '2026-10-23', '2026-10-30'])
        self.assertEqual([w['components'] for w in weeks], booked)

    def test_unbooked_components_inherit_two_hours_and_correct_utc_across_dst(self):
        weeks = self.stamp()
        for week in weeks:
            settings = week['components'][0]['settings']
            self.assertEqual((settings['sessionTime'], settings['durationMinutes']), ('09:00', 120))
            self.assertEqual(settings['teamsDurationMinutes'], 120)
            self.assertEqual(settings['sessionPurpose'], 'Keep outline')
            self.assertEqual(settings['teamsRecording'], 'record-transcribe')
        self.assertEqual([week['components'][0]['settings']['sessionDateTimeUtc'] for week in weeks],
                         ['2026-10-23T08:00:00+00:00', '2026-10-30T09:00:00+00:00'])

    def test_missing_imported_occurrence_has_planned_time_without_confirmed_teams_time(self):
        self.weeks[0]['components'][0]['settings'].update(teamsCalendarBinding='missing', teamsStartDateTimeUtc='')
        self.weeks[1]['components'][0]['settings'].update(teamsCalendarBinding='ambiguous', teamsStartDateTimeUtc='')
        for week in self.stamp():
            settings = week['components'][0]['settings']
            self.assertTrue(settings['sessionDateTimeUtc'])
            self.assertEqual(settings['teamsStartDateTimeUtc'], '')

    def test_booked_additional_primary_session_keeps_own_date_clock_and_link(self):
        extra = self.weeks[0]['components'][0]
        extra['settings'].update(
            teamsMeetingScope='additional', extraTeamsMeetingUrl='https://example.invalid/masterclass',
            liveSessionUrl='https://example.invalid/masterclass', teamsMeetingUrl='https://example.invalid/masterclass',
            extraTeamsStartDateTimeUtc='2026-10-02T14:00:00Z',
            sessionDate='2026-10-02', sessionTime='15:00', durationMinutes=90,
            sessionDateTimeUtc='2026-10-02T14:00:00Z',
        )
        before = copy.deepcopy(extra)
        # Insertion moves this week's main-calendar slot, and even a main
        # reschedule must not move the independent additional event.
        self.plan['sessions'][0].update(date='2026-10-30', rescheduled=True)
        self.stamp()
        self.assertEqual(self.weeks[0]['components'][0], before)
        links = self.n['authoring_session_links_by_catalogue'](['MOD-CLOCK'])['MOD-CLOCK']
        self.assertEqual(links[0]['date'], '2026-10-02')
        self.assertTrue(links[0]['additionalMeeting'])
        self.assertTrue(links[0]['bookedAtMicrosoft'])
        sessions = self.n['build_sessions_from_authoring_modules']([self.module])
        self.assertEqual((sessions[0]['startTime'], sessions[0]['endTime']), ('15:00', '16:30'))

    def test_plan_endpoint_fills_missing_module_clocks_from_its_own_group_without_mutation(self):
        self.module.pop('session_start_time')
        self.module.pop('session_end_time')
        before = copy.deepcopy(self.module)
        result = self.n['curriculum_module_session_plan'](types.SimpleNamespace(method='GET', GET={'weeks': '2'}), 'MOD-CLOCK')
        planned_module = self.n['module_session_plan_for_weeks'].call_args.args[0]
        self.assertEqual(planned_module['session_start_time'], '09:00')
        self.assertEqual(planned_module['session_end_time'], '11:00')
        self.assertEqual(result['moduleCatalogueId'], 'MOD-CLOCK')
        self.n['fetch_group_row'].assert_called_once_with('GROUP-CLOCK')
        self.assertEqual(self.module, before)

    def test_plan_endpoint_preserves_calendar_week_windows_including_paused_weeks(self):
        self.module['week_boundary_mode'] = 'calendar'
        self.plan['weeks'] = [
            {'weekNumber': 1, 'startDate': '2026-10-19', 'endDate': '2026-10-25',
             'holidayWeek': False, 'holidays': []},
            {'weekNumber': 2, 'startDate': '2026-10-26', 'endDate': '2026-11-01',
             'holidayWeek': True, 'holidays': [{'label': 'Synthetic closure', 'startDate': '2026-10-30', 'endDate': '2026-10-30'}]},
        ]
        for sessions in (copy.deepcopy(self.plan['sessions']), []):
            with self.subTest(sessions=sessions):
                self.plan['sessions'] = sessions
                before = copy.deepcopy(self.plan)
                result = self.n['curriculum_module_session_plan'](
                    types.SimpleNamespace(method='GET', GET={'weeks': '2'}), 'MOD-CLOCK')
                self.assertEqual(result['weeks'], before['weeks'])
                self.assertEqual(result['sessions'], sessions)
                self.assertEqual(self.plan, before)

    def test_plan_endpoint_keeps_legacy_numeric_week_count(self):
        for query in ({'weeks': '3'}, {}):
            with self.subTest(query=query):
                result = self.n['curriculum_module_session_plan'](
                    types.SimpleNamespace(method='GET', GET=query), 'MOD-CLOCK')
                self.assertEqual(result['weeks'], int(query.get('weeks', '2')))
                self.assertEqual(result['sessions'], self.plan['sessions'])

    def test_group_clock_is_inherited_when_module_has_no_clock(self):
        module = {'module_catalogue_id': 'MOD-CLOCK', 'group_id': 'GROUP-CLOCK'}
        settings = self.stamp(module, self.module)[0]['components'][0]['settings']
        self.assertEqual((settings['sessionTime'], settings['durationMinutes']), ('09:00', 120))
        sessions = self.n['build_sessions_from_authoring_modules']([module], groups_by_id={'GROUP-CLOCK': self.module})
        self.assertEqual((sessions[0]['startTime'], sessions[0]['endTime']), ('09:00', '11:00'))

    def test_booked_occurrence_and_other_module_are_unchanged(self):
        self.weeks[0]['components'][0]['settings'].update(teamsLiveSessionId='LIVE-1', teamsSessionNumber=1,
            teamsEventId='EVENT-1', sessionTime='11:00', durationMinutes=90)
        before = copy.deepcopy(self.weeks[0]['components'][0])
        untouched = copy.deepcopy(self.module)
        self.stamp()
        self.assertEqual(self.weeks[0]['components'][0], before)
        self.assertEqual(self.module, untouched)
        self.assertEqual(self.weeks[1]['components'][0]['settings']['durationMinutes'], 120)

    def test_header_uses_confirmed_date_when_calendar_numbering_omits_weeks(self):
        settings = self.weeks[0]['components'][0]['settings']
        settings.update(sessionDate='2026-11-06', teamsLiveSessionId='LIVE-1', teamsSessionNumber=1,
                        teamsOccurrenceId='OCC-1', liveSessionUrl='https://example.invalid/confirmed')
        original = copy.deepcopy(self.weeks[0]['components'])
        result = self.stamp()[0]
        self.assertEqual((result['sessionDate'], result['sessionDay']), ('2026-11-06', 'Friday'))
        self.assertEqual(result['components'], original)

    def test_unverified_binding_cannot_replace_planned_header(self):
        self.weeks[0]['components'][0]['settings'].update(
            sessionDate='2026-11-06', teamsLiveSessionId='LIVE-1', teamsSessionNumber=1,
            teamsCalendarBinding='unverified')
        self.assertEqual(self.stamp()[0]['sessionDate'], '2026-10-23')

    def test_booking_outside_edited_module_window_keeps_planned_heading_drift(self):
        self.module.update(start_date='2026-10-01', end_date='2026-10-31')
        self.weeks[0]['components'][0]['settings'].update(
            sessionDate='2026-11-06', teamsLiveSessionId='LIVE-1', teamsSessionNumber=1)
        original = copy.deepcopy(self.weeks[0]['components'])
        self.assertEqual(self.stamp()[0]['sessionDate'], '2026-10-23')
        self.assertEqual(self.weeks[0]['components'], original)

    def test_additional_meeting_does_not_supply_the_main_week_header(self):
        main = self.weeks[0]['components'][0]
        main['settings'].update(sessionDate='2026-11-06', teamsLiveSessionId='LIVE-1', teamsSessionNumber=1)
        extra = copy.deepcopy(main)
        extra['id'] = 'EXTRA'
        extra['settings'].update(sessionDate='2026-11-07', extraTeamsMeetingUrl='https://example.invalid/additional')
        self.weeks[0]['components'].insert(0, extra)
        self.assertEqual(self.stamp()[0]['sessionDate'], '2026-11-06')

    def test_per_day_clock_does_not_reuse_the_first_day_in_a_week(self):
        self.module['weekly_schedule'] = [
            {'day': 'Monday', 'startTime': '09:00', 'endTime': '11:00'},
            {'day': 'Thursday', 'startTime': '19:00', 'endTime': '20:30'},
        ]
        self.plan['sessions'][0].update(date='2026-09-07', day='Monday')
        self.plan['sessions'][1].update(date='2026-09-10', day='Thursday', weekNumber=1)
        self.weeks[0]['components'].extend(self.weeks.pop()['components'])
        values = [item['settings'] for item in self.stamp()[0]['components']]
        self.assertEqual([(item['sessionTime'], item['durationMinutes']) for item in values], [('09:00', 120), ('19:00', 90)])

    def test_explicit_confirmed_reschedule_overrides_the_weekly_pattern(self):
        self.module['session_overrides'] = {'1': {
            'date': '2026-10-23', 'startTime': '11:00', 'endTime': '12:30', 'durationMinutes': 90,
        }}
        self.plan['sessions'][0]['rescheduled'] = True
        self.weeks[0]['components'][0]['settings'].update(teamsLiveSessionId='LIVE-1', teamsSessionNumber=1)
        settings = self.stamp()[0]['components'][0]['settings']
        self.assertEqual((settings['sessionTime'], settings['durationMinutes']), ('11:00', 90))
        self.assertTrue(settings['sessionRescheduled'])

    def test_session_list_and_sync_verdict_resolve_the_same_clock_without_persisting(self):
        before = copy.deepcopy(self.weeks)
        sessions = self.n['build_sessions_from_authoring_modules']([self.module])
        keys, _ = self.n['module_expected_teams_occurrence_keys'](self.module, holidays=[])
        self.assertEqual([(session['startTime'], session['endTime']) for session in sessions], [('09:00', '11:00')] * 2)
        self.assertEqual(keys, ['2026-10-23T08:00', '2026-10-30T09:00'])
        self.assertEqual([session['componentId'] for session in sessions], ['COMP-0', 'COMP-1'])
        self.assertEqual(self.weeks, before)

    def test_session_list_and_verdict_keep_the_confirmed_booking(self):
        self.weeks[0]['components'][0]['settings'].update(teamsLiveSessionId='LIVE-1', teamsSessionNumber=1)
        # Taken by the series but not (yet) held by Microsoft: the attach walk
        # records every week it takes as the module calendar's.
        self.weeks[1]['components'][0]['settings']['teamsMeetingScope'] = 'main'
        sessions = self.n['build_sessions_from_authoring_modules']([self.module])
        keys, _ = self.n['module_expected_teams_occurrence_keys'](self.module, holidays=[])
        self.assertEqual((sessions[0]['startTime'], sessions[0]['endTime']), ('12:00', '13:00'))
        self.assertEqual(keys, ['2026-10-23T11:00', '2026-10-30T09:00'])

    def test_verdict_leaves_out_a_week_given_to_no_calendar_or_to_an_additional_meeting(self):
        """A week added after the calendar exists is not expected on it until someone gives it to it."""
        self.weeks[0]['components'][0]['settings'].update(teamsLiveSessionId='LIVE-1', teamsSessionNumber=1)
        keys, _ = self.n['module_expected_teams_occurrence_keys'](self.module, holidays=[])
        self.assertEqual(keys, ['2026-10-23T11:00'])
        self.weeks[1]['components'][0]['settings']['teamsMeetingScope'] = 'additional'
        keys, _ = self.n['module_expected_teams_occurrence_keys'](self.module, holidays=[])
        self.assertEqual(keys, ['2026-10-23T11:00'])

    def test_cairo_booking_keeps_its_zone_in_the_session_list_and_sync_verdict(self):
        for index, week in enumerate(self.weeks):
            week['components'][0]['settings'].update(teamsLiveSessionId='LIVE-EGYPT', teamsSessionNumber=index + 1,
                                                    sessionTimeZone='Africa/Cairo', sessionTime='09:00', durationMinutes=120)
        sessions = self.n['build_sessions_from_authoring_modules']([self.module])
        keys, _ = self.n['module_expected_teams_occurrence_keys'](self.module, holidays=[])
        self.assertEqual([session['timeZone'] for session in sessions], ['Africa/Cairo'] * 2)
        self.assertEqual(keys, ['2026-10-23T06:00', '2026-10-30T07:00'])

    def test_no_authored_date_is_invented_and_holiday_dates_stay_put(self):
        self.weeks[0]['components'][0]['settings']['sessionDate'] = ''
        self.plan['sessions'][0]['date'] = ''  # Neither the source plan nor the component names a date.
        self.module['cohort_id'] = 'COHORT-1'
        sessions = self.n['build_sessions_from_authoring_modules']([self.module], {'COHORT-1': [{'date': '2026-10-30'}]})
        self.assertEqual(len(sessions), 1)
        self.assertEqual(sessions[0]['date'], '2026-10-30')
        self.assertEqual(sessions[0]['skippedHolidays'], ['2026-10-30'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
