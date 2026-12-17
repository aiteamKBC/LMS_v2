"""Synthetic identity/clock regressions; no Django setup, database or network."""
import ast
import copy
from datetime import date, datetime, timezone
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch

from curriculum_api.live_session_delivery import (
    authored_calendar_slots, delivery_settings, resolve_occurrence,
)


def occurrence(number, day, **changes):
    return {'id': f'O{number}', 'live_session_id': 'S', 'module_catalogue_id': 'M',
            'session_number': number, 'scheduled_start': datetime(2026, 12, day, 12),
            'scheduled_end': datetime(2026, 12, day, 14), 'timezone': 'GMT Standard Time',
            'status': 'scheduled', 'join_url': f'https://example.invalid/occurrence-{number}', **changes}


class DeliveryIdentityTests(unittest.TestCase):
    def setUp(self):
        self.settings = {'teamsLiveSessionId': 'S', 'teamsSessionNumber': 10,
                         'teamsOccurrenceId': 'O10', 'sessionDate': '2026-12-16'}
        self.rows = [occurrence(10, 9), occurrence(11, 16)]

    def test_saved_identity_wins_over_a_stale_date_and_position(self):
        self.assertEqual(resolve_occurrence(self.settings, self.rows, 'M')['id'], 'O10')
        self.assertEqual(delivery_settings(self.rows[0])['sessionDate'], '2026-12-09')
        self.assertEqual(self.settings['sessionDate'], '2026-12-16')

    def test_legacy_series_number_also_wins_over_a_stale_date(self):
        del self.settings['teamsOccurrenceId']
        self.assertEqual(resolve_occurrence(self.settings, self.rows, 'M')['id'], 'O10')

    def test_conflicting_identity_or_other_module_never_guesses_a_binding(self):
        for changes in ({'teamsSessionNumber': 11}, {'teamsLiveSessionId': 'OTHER'},
                        {'teamsOccurrenceId': 'MISSING'}):
            self.assertIsNone(resolve_occurrence({**self.settings, **changes}, self.rows, 'M'))
        self.assertIsNone(resolve_occurrence(self.settings, self.rows, 'OTHER'))

    def test_occurrence_identity_wins_over_cached_session_number(self):
        settings = {**self.settings, 'teamsSessionNumber': 11}
        self.assertEqual(resolve_occurrence(settings, self.rows, 'M', calendar_identity=True)['id'], 'O10')
        self.assertIsNone(resolve_occurrence(settings, self.rows, 'M'))
        self.assertEqual(settings['teamsSessionNumber'], 11)
        # Without an immutable occurrence key, the series ordinal is still required.
        del settings['teamsOccurrenceId']
        self.assertEqual(resolve_occurrence(settings, self.rows, 'M')['id'], 'O11')

    def test_ambiguous_and_unverified_bindings_remain_unresolved(self):
        self.assertIsNone(resolve_occurrence(self.settings, self.rows + [self.rows[0]], 'M'))
        for status in ('missing', 'ambiguous', 'unverified'):
            self.assertIsNone(resolve_occurrence({**self.settings, 'teamsCalendarBinding': status}, self.rows))
        self.assertIsNone(resolve_occurrence({'sessionDate': '2026-12-09'}, self.rows))

    def test_additional_meeting_uses_its_own_series_not_inherited_identity(self):
        extra = occurrence(1, 18, live_session_id='EXTRA', id='EXTRA-O')
        settings = {**self.settings, 'extraTeamsMeetingUrl': 'https://example.invalid/extra',
                    'extraTeamsLiveSessionId': 'EXTRA'}
        self.assertEqual(resolve_occurrence(settings, [*self.rows, extra], 'M')['id'], 'EXTRA-O')

    def test_business_clock_keeps_utc_and_dst_in_step(self):
        for instant, local in ((datetime(2026, 10, 24, 23, 30), '00:30'),
                               (datetime(2026, 10, 26, 0, 30), '00:30')):
            row = occurrence(1, 9, scheduled_start=instant,
                             scheduled_end=instant.replace(hour=instant.hour + 1) if instant.hour < 23
                             else datetime(2026, 10, 25, 0, 30))
            clock = delivery_settings(row)
            self.assertEqual(clock['sessionTime'], local)
            self.assertEqual(clock['sessionDate'], '2026-10-25' if instant.day == 24 else '2026-10-26')
            self.assertEqual(clock['durationMinutes'], 60)
            self.assertTrue(clock['sessionDateTimeUtc'].endswith('+00:00'))

    def test_incomplete_clock_does_not_fabricate_a_date(self):
        self.assertEqual(delivery_settings(occurrence(1, 9, scheduled_end=None)), {})


class CalendarIdentityTests(unittest.TestCase):
    def setUp(self):
        self.weeks = [dict(id=f'W{i}', module_catalogue_id='M', week_number=i + 1, title=title)
                      for i, title in enumerate(('Master class', 'Scope Definition and WBS', 'Next topic'))]
        self.cards = [dict(id=f'C{i}', module_catalogue_id='M', week_id=week['id'], type='live_session',
                           live_sessions_link='https://example.invalid/master' if i == 0 else '',
                           live_session_settings=({'sessionDate': '2026-12-02', 'sessionTime': '10:00', 'durationMinutes': 90}
                               if i == 0 else {'teamsLiveSessionId': 'S', 'teamsSessionNumber': i,
                                              'teamsOccurrenceId': f'O{i}'}))
                      for i, week in enumerate(self.weeks)]
        self.series = [dict(id='S', module_catalogue_id='M', timezone='GMT Standard Time')]
        self.occurrences = [occurrence(1, 9, status='completed'), occurrence(2, 16)]
        self.plan = {'warnings': [], 'sessions': [dict(sessionNumber=i + 1, date=day)
                     for i, day in enumerate(('2026-12-02', '2026-12-09', '2026-12-16'))]}

    def slots(self):
        return authored_calendar_slots('M', self.weeks, self.cards, self.series, self.occurrences, self.plan, 1)

    def test_leading_unbound_event_does_not_consume_a_teams_occurrence(self):
        slots = self.slots()
        self.assertEqual(len(slots), 3)
        scope = next(s for s in slots if s['occurrence'].get('id') == 'O1')
        self.assertEqual((scope['week']['title'], scope['session']['date']), ('Scope Definition and WBS', '2026-12-09'))
        master = next(s for s in slots if not s['occurrence'])
        self.assertEqual(master['session']['date'], '2026-12-02')
        self.assertEqual(master['series'], {})

    def test_drag_and_sparse_numbering_keep_the_bound_week(self):
        self.weeks.reverse()
        for i, week in enumerate(self.weeks):
            week['week_number'] = i + 1
        self.occurrences[1]['session_number'] = 11
        self.cards[2]['live_session_settings']['teamsSessionNumber'] = 11
        by_id = {s['occurrence'].get('id'): s for s in self.slots()}
        self.assertEqual(by_id['O1']['week']['title'], 'Scope Definition and WBS')
        self.assertEqual(by_id['O2']['week']['title'], 'Next topic')

    def test_moving_one_component_keeps_its_own_lesson_title(self):
        self.cards[1]['title'] = 'Live Teams Session Scope Definition and WBS'
        self.cards[1]['week_id'] = self.weeks[2]['id']
        booked = next(s for s in self.slots() if s['occurrence'].get('id') == 'O1')
        self.assertEqual(booked['title'], 'Scope Definition and WBS')
        self.assertEqual(booked['session']['date'], '2026-12-09')
        self.assertEqual(booked['week']['title'], 'Next topic')

    def test_multiple_sessions_in_one_week_keep_distinct_occurrences(self):
        self.cards[2]['week_id'] = self.cards[1]['week_id']
        slots = [s for s in self.slots() if s['occurrence']]
        self.assertEqual(len(slots), 2)
        self.assertEqual({s['occurrence']['id'] for s in slots}, {'O1', 'O2'})

    def test_newer_additional_series_does_not_replace_the_primary(self):
        extra = dict(id='EXTRA', module_catalogue_id='M', timezone='GMT Standard Time')
        self.series.insert(0, extra)
        self.occurrences.append(occurrence(1, 18, id='EXTRA-O', live_session_id='EXTRA'))
        self.cards.append({**self.cards[2], 'id': 'EXTRA-C', 'live_session_settings': {
            **self.cards[2]['live_session_settings'], 'extraTeamsLiveSessionId': 'EXTRA',
            'extraTeamsMeetingUrl': 'https://example.invalid/extra'}})
        slots = self.slots()
        self.assertEqual(len([s for s in slots if s['occurrence']]), 3)
        self.assertTrue(next(s for s in slots if s['occurrence'].get('id') == 'O1')['primary'])
        self.assertFalse(next(s for s in slots if s['occurrence'].get('id') == 'EXTRA-O')['primary'])

    def test_conflicting_cards_get_a_neutral_label_instead_of_someone_elses_topic(self):
        self.cards[2]['live_session_settings'] = copy.deepcopy(self.cards[1]['live_session_settings'])
        booked = next(s for s in self.slots() if s['occurrence'].get('id') == 'O1')
        self.assertIsNone(booked['week'])
        self.assertIsNone(booked['component'])
        self.assertIn('multiple course weeks', booked['warning'])

    def test_module_without_explicit_bindings_retains_legacy_calendar_path(self):
        for card in self.cards:
            card['live_session_settings'] = {}
        self.assertIsNone(self.slots())

    def test_shared_only_module_keeps_the_existing_shared_source_resolution(self):
        self.series = []
        self.assertIsNone(self.slots())

    def test_retired_unclaimed_occurrences_are_not_restored_as_calendar_slots(self):
        for status in ('cancelled', 'deleted', 'superseded', 'failed'):
            self.occurrences.append(occurrence(99, 20, id='OLD', status=status))
            self.assertNotIn('OLD', {s['occurrence'].get('id') for s in self.slots()})
            self.occurrences.pop()

    def test_missing_binding_stays_visible_without_borrowing_another_meeting(self):
        self.cards[1]['live_session_settings']['teamsOccurrenceId'] = 'MISSING'
        self.cards[1]['live_session_settings']['sessionDate'] = '2026-12-09'
        unresolved = next(s for s in self.slots() if s['component'] and s['component']['id'] == 'C1')
        self.assertEqual(unresolved['occurrence'], {})
        self.assertIn('needs review', unresolved['warning'])

    def test_unbooked_second_slot_does_not_reuse_the_booked_first_slot(self):
        self.cards = self.cards[1:]
        self.cards[1]['week_id'] = self.cards[0]['week_id']
        self.cards[1]['live_session_settings'] = {}
        self.weeks = [self.weeks[1]]
        slots = authored_calendar_slots('M', self.weeks, self.cards, self.series, self.occurrences,
            {'sessions': [{'sessionNumber': 1, 'date': '2026-12-09'}, {'sessionNumber': 2, 'date': '2026-12-11'}]}, 2)
        unbooked = next(s for s in slots if not s['occurrence'])
        self.assertEqual(unbooked['session']['date'], '2026-12-11')

    def collect_events(self):
        # The calendar builders moved out of the coach_api.views facade.
        path = Path(__file__).parents[1] / 'coach_api' / 'timetable' / 'application' / 'live_sessions.py'
        nodes = [n for n in ast.parse(path.read_text(encoding='utf-8-sig')).body
                 if isinstance(n, ast.FunctionDef) and n.name in {'collect_live_session_events', 'build_live_session_calendar_event'}]
        row = dict(id='M', module_name='Example', start_date='2026-12-02', sessions_number=3,
                   session_week_day='Wednesday', session_start_time='09:00', session_end_time='10:00',
                   _meta={'module_catalogue_id': 'M', 'cohort_id': 'CO'})
        data = {'weeks': self.weeks, 'cards': self.cards, 'series': self.series, 'occ': self.occurrences}
        ns = dict(date=date, datetime=datetime, datetime_timezone=timezone,
                  timezone=SimpleNamespace(get_default_timezone_name=lambda: 'Europe/London'),
                  TIMETABLE_DEFAULT_DURATION_MINUTES=60, clean_text=lambda x: str(x or '').strip(),
                  parse_int=lambda x, default=0: int(x) if x not in (None, '') else default,
                  parse_time_value=lambda x: datetime.strptime(x, '%H:%M').time() if x else None,
                  schedule_time_parts=lambda x: ('', ''), delivery_days_per_week=lambda x: 1,
                  parse_date=lambda x: date.fromisoformat(x), fetch_cohort_selected_holidays=lambda x: [],
                  build_module_session_plan=lambda *args: self.plan,
                  AUTHORING_WEEKS_TABLE='weeks', AUTHORING_COMPONENTS_TABLE='cards',
                  LIVE_SESSIONS_TABLE='series', LIVE_SESSION_OCCURRENCES_TABLE='occ',
                  get_program_config_rows=lambda: [], program_config_by_id=lambda x: {},
                  authoring_modules_as_training_rows=lambda **kwargs: [row], is_operational_training_row=lambda x: True,
                  programme_identity=lambda *args: {'name': 'Programme'},
                  actual_cohort_identity=lambda *args: {'id': 'CO', 'name': 'Cohort'},
                  actual_group_identity=lambda *args: {'id': 'G', 'name': 'Group'},
                  active_week_rows=lambda rows: rows, active_component_rows=lambda rows: rows,
                  authoring_fetch_all=lambda table, *args, **kwargs: data[table])
        calendar = ModuleType('curriculum_api.delivery_calendar')
        calendar.read_module_calendar_context = lambda rows: rows
        calendar.module_session_plan_for_count = lambda *args: self.plan
        shared = ModuleType('learner_api.calendar_shared_delivery')
        shared.read_shared_calendar_slots = lambda *args: getattr(self, 'shared_deliveries', {})
        shared.apply_shared_calendar_slot = lambda event, delivery: {**event, 'occurrenceId': delivery['teamsOccurrenceId'],
            'date': delivery['sessionDate'], 'startsAt': delivery['sessionDateTimeUtc'], 'meetingLink': delivery['liveSessionUrl']}
        with patch.dict(sys.modules, {'curriculum_api.delivery_calendar': calendar, 'learner_api.calendar_shared_delivery': shared}):
            exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), 'exec'), ns)
            events = ns['collect_live_session_events']('', '', require_coach_access=False,
                                                       include_past=True, learner_module_ids=['M'])
        return events

    def test_actual_calendar_entry_point_preserves_titles_dates_join_and_keys(self):
        events = self.collect_events()
        scope = next(e for e in events if e['occurrenceId'] == 'O1')
        self.assertTrue(scope['title'].endswith('Scope Definition and WBS'))
        self.assertEqual(scope['date'], '2026-12-09')
        self.assertEqual(scope['status'], 'completed')
        self.assertEqual(scope['meetingLink'], 'https://example.invalid/occurrence-1')
        self.assertEqual(scope['id'], 'live-session-M-1')
        self.assertEqual((scope['startHour'], scope['endHour'], scope['durationMinutes']), (12, 14, 120))
        master = next(e for e in events if e['occurrenceId'] is None)
        self.assertEqual(master['id'], 'live-session-M-component-C0')
        self.assertEqual((master['startHour'], master['durationMinutes']), (10, 90))
        self.assertEqual(master['timeLabel'], '10:00 - 11:30')
        self.assertEqual(len({e['id'] for e in events}), len(events))

    def test_calendar_does_not_generate_a_replacement_for_a_missing_occurrence(self):
        self.cards[1]['live_session_settings']['teamsOccurrenceId'] = 'MISSING'
        self.cards[1]['live_session_settings']['sessionDate'] = '2026-12-23'
        events = self.collect_events()
        self.assertNotIn('live-session-M-component-C1', {e['id'] for e in events})
        self.assertEqual(next(e for e in events if e['occurrenceId'] == 'O1')['date'], '2026-12-09')

    def test_calendar_booked_date_survives_planner_warnings_and_stale_ordinal(self):
        self.plan['warnings'] = ['Calendar policy needs review']
        self.cards[1]['live_session_settings']['teamsSessionNumber'] = 99
        events = self.collect_events()
        booked = next(e for e in events if e['occurrenceId'] == 'O1')
        self.assertEqual(booked['date'], '2026-12-09')
        self.assertTrue(booked['title'].endswith('Scope Definition and WBS'))
        self.assertTrue(all(e['occurrenceId'] for e in events))


    def test_own_additional_series_does_not_displace_a_verified_shared_delivery(self):
        self.shared_deliveries = {'W0': {'teamsOccurrenceId':'SHARED-O', 'sessionDate':'2026-12-03',
            'sessionDateTimeUtc':'2026-12-03T10:00:00+00:00', 'liveSessionUrl':'https://example.invalid/shared'}}
        events=self.collect_events()
        shared=next(e for e in events if e['occurrenceId']=='SHARED-O')
        self.assertEqual(shared['date'],'2026-12-03')
        self.assertEqual(shared['meetingLink'],'https://example.invalid/shared')
        self.assertEqual(shared['id'],'live-session-M-component-C0')
        self.assertEqual(next(e for e in events if e['occurrenceId']=='O1')['date'],'2026-12-09')


class LearnerDeliveryProjectionTests(unittest.TestCase):
    def project(self, component):
        from curriculum_api.live_session_delivery import aware
        path = Path(__file__).parents[1] / 'learner_api' / 'live_session_access.py'
        names = {'is_live', '_occurrence', 'session_access', 'annotate_access'}
        nodes = [n for n in ast.parse(path.read_text(encoding='utf-8-sig')).body
                 if isinstance(n, ast.FunctionDef) and n.name in names]
        row = occurrence(10, 9, status='completed')
        ns = dict(aware=aware, resolve_occurrence=resolve_occurrence, delivery_settings=delivery_settings,
                  MESSAGES=ast.literal_eval(next(n for n in ast.parse(path.read_text(encoding='utf-8-sig')).body
                      if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='MESSAGES' for t in n.targets)).value),
                  INVALID={'cancelled','canceled','deleted','superseded','failed'},
                  timezone=SimpleNamespace(now=lambda:datetime(2026,12,10,tzinfo=timezone.utc)),
                  _read=lambda *args:[row], match_session=lambda *args:None)
        recordings = ModuleType('curriculum_api.recording_views')
        recordings.recording_completion_evidence = lambda *args:{'O10':{'ready':True}}
        with patch.dict(sys.modules, {'curriculum_api.recording_views': recordings}):
            exec(compile(ast.Module(body=nodes,type_ignores=[]),str(path),'exec'),ns)
            return ns['annotate_access'](SimpleNamespace(pk=7,learner_type='commercial'),[component])[0]

    def test_learner_header_and_recording_gate_use_the_same_booked_clock(self):
        card = dict(componentId='C',moduleId='M',type='live_session',teamsLiveSessionId='S',
                    teamsOccurrenceId='O10',teamsSessionNumber=10,sessionDate='2026-12-16',
                    sessionDateTimeUtc='2026-12-16T12:00:00Z',durationMinutes=60,
                    liveSessionUrl='https://example.invalid/retained')
        result=self.project(card)
        self.assertEqual(result['sessionDate'],'2026-12-09')
        self.assertEqual(result['sessionDateTimeUtc'],'2026-12-09T12:00:00+00:00')
        self.assertEqual(result['durationMinutes'],120)
        self.assertTrue(result['liveSessionAccess']['open'])
        self.assertEqual(result['liveSessionUrl'],card['liveSessionUrl'])
        self.assertEqual(card['sessionDate'],'2026-12-16')

    def test_unverified_or_conflicting_binding_never_opens_another_session(self):
        for changes in ({'_liveSessionBindingBlocked':True},{'teamsSessionNumber':11}):
            result=self.project({'componentId':'C','moduleId':'M','type':'live_session','teamsLiveSessionId':'S',
                                 'teamsOccurrenceId':'O10','teamsSessionNumber':10,**changes})
            self.assertFalse(result['liveSessionAccess']['open'])

    def test_calendar_query_reads_compact_identity_without_full_content(self):
        path=Path(__file__).parent/'catalogue'/'infrastructure'/'authoring_sql.py'
        node=next(n for n in ast.parse(path.read_text(encoding='utf-8-sig')).body
                  if isinstance(n,ast.FunctionDef) and n.name=='authoring_select_sql')
        import re
        ns=dict(re=re,
                database_reads=SimpleNamespace(AUTHORING_KSB_MAPPINGS_TABLE='ksb_mappings'),
                ksb_read_store=SimpleNamespace(PLACEMENT_FIELDS=(), relation=None),
                derived_placement_names_sql=lambda table:{},
                quote_ident=lambda value:'"'+value+'"',
                learning_read_table=lambda table:'"curriculum"."'+table+'"')
        exec(compile(ast.Module(body=[node],type_ignores=[]),str(path),'exec'),ns)
        query=ns['authoring_select_sql']('components','module_catalogue_id=ANY(%s)',
                columns=['id','status','live_session_settings'],
                column_names=lambda table:{'id','status','settings_json'},
                quote_ident=ns['quote_ident'], learning_read_table=ns['learning_read_table'])
        self.assertIn('jsonb_build_object(',query)
        self.assertIn("'teamsOccurrenceId', settings_json->'teamsOccurrenceId'",query)
        self.assertNotIn('"settings_json"',query)
        self.assertNotIn('readingContent',query)
        self.assertIn('module_catalogue_id=ANY(%s)',query)


if __name__ == '__main__':
    unittest.main()
