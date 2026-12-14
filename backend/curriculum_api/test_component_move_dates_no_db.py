"""Moving existing content must preserve delivery, calendar identity and closed-week rules."""
import ast
import copy
import json
import logging
import unittest
import uuid
from collections import defaultdict
from contextlib import nullcontext
from datetime import date, datetime, timezone
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

from config.time_zones import calendar_zone
from curriculum_api.component_schedule import component_schedule_slot, normalise_component_type, parse_int
from curriculum_api.week_plan_alignment import week_plan_offset
from curriculum_api.live_holiday_policy import without_new_closed_live
import curriculum_api


@lru_cache(maxsize=1)
def view_tree():
    return ast.parse(Path(__file__).with_name('views.py').read_text(encoding='utf-8-sig'))


def load_views(names):
    namespace = dict(
        defaultdict=defaultdict, parse_int=parse_int,
        clean_str=lambda value: str(value or '').strip(),
        format_date=lambda value: str(value or '')[:10],
        parse_date=lambda value: date.fromisoformat(value),
        normalise_component_type=normalise_component_type,
        unique=lambda values: list(dict.fromkeys(values)),
        logger=logging.getLogger(__name__),
    )
    nodes = [node for node in view_tree().body if isinstance(node, ast.FunctionDef) and node.name in names]
    assert len(nodes) == len(names)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), 'views.py', 'exec'), namespace)
    return namespace


DATES = ['2026-12-16', '2026-12-23', '2026-12-30', '2027-01-06', '2027-01-13', '2027-01-20', '2027-01-27']


class ComponentMoveDateTests(unittest.TestCase):
    def setUp(self):
        self.network = patch('socket.socket.connect', side_effect=AssertionError('External access forbidden'))
        self.network.start()
        self.addCleanup(self.network.stop)
        self.n = load_views({'apply_module_session_plan_to_weeks', 'authoring_session_links_by_catalogue', 'module_structure_uses_session_rows'})
        self.plan = [{'sessionNumber': index + 1, 'weekNumber': index + 1, 'date': day, 'day': 'Wednesday'}
                     for index, day in enumerate(DATES)]
        self.slots = [[slot] for slot in self.plan]
        self.weeks = [{'id': f'W{index}', 'components': []} for index in range(len(DATES))]

    def stamp(self, weeks, slots=None, plan=None):
        self.n.update(
            module_week_boundary_mode=lambda module: '',
            module_week_delivery_slots=lambda *args, **kwargs: (slots or self.slots, plan or self.plan),
            module_session_clock=lambda *args, **kwargs: ('10:00', '11:00', 60),
            module_live_session_clock=lambda *args, **kwargs: ('10:00', '11:00', 60),
            calendar_clock_to_utc_iso=lambda day, clock, zone: f'{day}T{clock}:00Z',
        )
        self.n['apply_module_session_plan_to_weeks'](
            {'start_date': DATES[0], 'end_date': DATES[-1]}, {}, weeks, holidays=[])
        return weeks

    def live(self, **settings):
        return {'id': 'L10', 'type': 'live-session', 'settings': {
            'sessionDate': DATES[0], 'sessionTime': '10:00', 'durationMinutes': 60,
            'sessionScheduleWeekId': 'W0', 'sessionScheduleSlot': 1, **settings,
        }}

    def test_saved_move_keeps_reading_weeks_and_january_dates(self):
        for booked in (False, True):
            with self.subTest(booked=booked):
                live = self.live(**({'teamsLiveSessionId': 'synthetic-series', 'teamsSessionNumber': 1,
                                    'teamsOccurrenceId': 'synthetic-occurrence'} if booked else {}))
                weeks = copy.deepcopy(self.weeks)
                weeks[2]['components'].append(live)
                original = copy.deepcopy(live['settings'])
                self.stamp(weeks)
                self.assertEqual([week['sessionDate'] for week in weeks], DATES)
                self.assertEqual(live['settings']['sessionDate'], DATES[0])
                if booked:
                    self.assertEqual(live['settings'], original)
                self.assertEqual(self.stamp(copy.deepcopy(weeks)), weeks)

    def test_reordered_components_keep_their_original_slots(self):
        weeks = copy.deepcopy(self.weeks)
        first, second = self.live(), self.live(sessionScheduleSlot=2, sessionDate='2026-12-18')
        second['id'] = 'SECOND'
        weeks[0]['components'] = [second, first]
        slots = copy.deepcopy(self.slots)
        slots[0].append({'sessionNumber': 8, 'weekNumber': 1, 'date': '2026-12-18', 'day': 'Friday'})
        self.stamp(weeks, slots=slots)
        self.assertEqual([component['settings']['sessionDate'] for component in weeks[0]['components']],
                         ['2026-12-18', DATES[0]])
        self.assertEqual(weeks[0]['sessionDate'], DATES[0])

    def test_deleted_schedule_week_does_not_assign_a_different_slot(self):
        live = self.live(sessionScheduleWeekId='removed-week')
        self.weeks[2]['components'] = [live]
        original = copy.deepcopy(live['settings'])
        self.stamp(self.weeks)
        self.assertEqual(live['settings'], original)
        self.assertEqual(component_schedule_slot(live['settings'], 2, 0, self.weeks, self.slots), {})

    def test_explicit_delivery_change_still_moves_the_original_slot(self):
        live = self.live()
        self.weeks[2]['components'] = [live]
        self.plan[0]['date'] = '2026-12-17'
        self.stamp(self.weeks)
        self.assertEqual(live['settings']['sessionDate'], '2026-12-17')

    def test_calendar_session_reader_resolves_the_saved_schedule_not_content_position(self):
        live = self.live()
        self.n.update(
            active_component_rows=lambda rows: rows, active_week_rows=lambda rows: rows,
            component_builder_settings=lambda row: row['settings'],
            delivery_slots_by_catalogue=lambda *args, **kwargs: {'MODULE': (self.slots, self.plan)},
            live_session_meeting_scope=lambda *args: 'main', module_has_booked_series=lambda settings: False,
            authoring_fetch_all=Mock(side_effect=AssertionError('Database forbidden')),
            resolved_live_session_date=lambda settings, offset, slots, plan, **kwargs:
                slots[offset]['date'] if offset < len(slots) else settings.get('sessionDate'),
            logger=Mock(),
        )
        links = self.n['authoring_session_links_by_catalogue'](
            ['MODULE'], week_rows=[{**week, 'module_catalogue_id': 'MODULE'} for week in self.weeks],
            component_rows=[{**live, 'week_id': 'W2', 'module_catalogue_id': 'MODULE'}])
        self.assertEqual(links['MODULE'][0]['date'], DATES[0])
        self.assertEqual(links['MODULE'][0]['weekId'], 'W2')
        self.assertEqual(links['MODULE'][0]['componentId'], 'L10')

    def test_moving_confirmed_content_does_not_shift_leading_materials_alignment(self):
        plan = [{'weekNumber': index + 1, 'date': day} for index, day in enumerate(DATES[:2])]
        weeks = [{'id': f'W{index}', 'components': []} for index in range(3)]
        for index, day in enumerate(DATES[:2]):
            weeks[0]['components'].append({'type': 'live-session', 'settings': {
                'teamsOccurrenceId': f'confirmed-{index}', 'sessionDate': day,
                'sessionScheduleWeekId': f'W{index + 1}', 'sessionScheduleSlot': 1,
            }})
        self.assertEqual(week_plan_offset(weeks, plan), 1)

    def holiday_save(self, component, stored):
        weeks = copy.deepcopy(self.weeks)
        weeks[2]['components'] = [component]
        views = SimpleNamespace(
            frontend_component_type=lambda value: 'live-session' if normalise_component_type(value) == 'live_session' else value,
            stored_component_type=normalise_component_type,
            ModuleAuthoringValidationError=ValueError,
        )
        plan = {'closedWeeks': [{'weekNumber': 3, 'startDate': DATES[2], 'endDate': DATES[2], 'holidays': []}]}
        with patch.object(curriculum_api, 'views', views, create=True), \
                patch('curriculum_api.live_holiday_policy.module_closure_plan', return_value=plan), \
                patch('curriculum_api.live_holiday_policy.closed_week_ids', return_value={'W2'}):
            return without_new_closed_live({}, weeks, stored)

    def test_content_move_under_closed_week_keeps_existing_delivery(self):
        for previous_week in ('W0', 'W1'):
            with self.subTest(previous_week=previous_week):
                live = self.live()
                original = copy.deepcopy(live['settings'])
                if previous_week == 'W0':
                    original.pop('sessionScheduleWeekId')
                    original.pop('sessionScheduleSlot')
                saved = self.holiday_save(live, [{'id': live['id'], 'week_id': previous_week,
                    'type': 'live_session', 'settings_json': json.dumps(original)}])
                self.assertEqual(saved[2]['components'], [live])
                self.assertEqual(saved[2]['components'][0]['settings']['sessionDate'], DATES[0])

    def test_copied_identity_cannot_introduce_a_live_into_closed_week(self):
        saved = self.holiday_save(self.live(), [])
        self.assertEqual(saved[2]['components'], [])

    def test_content_binding_cannot_bypass_an_actual_holiday_reschedule(self):
        live = self.live()
        stored = {'id': live['id'], 'week_id': 'W0', 'type': 'live_session',
                  'settings': {'sessionDate': DATES[0]}}
        live['settings']['sessionDate'] = DATES[2]
        with self.assertRaises(ValueError):
            self.holiday_save(live, [stored])

    def test_changed_schedule_owner_cannot_bypass_holiday_policy(self):
        live = self.live(sessionScheduleWeekId='W1')
        with self.assertRaises(ValueError):
            self.holiday_save(live, [{'id': live['id'], 'week_id': 'W0', 'type': 'live_session',
                'settings': {'sessionDate': DATES[0]}}])




class AttachmentMoveTests(unittest.TestCase):
    def setUp(self):
        network = patch('socket.socket', side_effect=AssertionError('Network forbidden'))
        network.start()
        self.addCleanup(network.stop)
        self.series = {'id': 'LIVE-1', 'module_catalogue_id': 'MOD-1', 'join_url': 'https://teams.microsoft.com/meet/one',
                       'timezone': 'Egypt Standard Time', 'warnings': [], 'duration_minutes': 120}
        self.components = [{'id': f'COMP-{i}', 'week_id': f'WEEK-{i}', 'type': 'live_session', 'settings_json': {
            'sessionDate': f'2026-10-{23 + i * 7}', 'sessionTime': '12:00', 'sessionPurpose': 'Keep outline',
            'recordingUrl': 'https://example.invalid/saved-recording',
        }} for i in range(2)]
        self.occurrences = [{'id': f'OCC-{i}', 'session_number': i + 1, 'graph_event_id': f'EVENT-{i}',
            'scheduled_start': f'2026-10-{23 + i * 7}T0{6 + i}:00:00Z',
            'scheduled_end': f'2026-10-{23 + i * 7}T0{8 + i}:00:00Z',
            'join_url': f'https://teams.microsoft.com/meet/{i}', 'status': 'scheduled'} for i in range(2)]
        self.writes = []
        self.n = dict(datetime=datetime, timezone=timezone, ZoneInfo=ZoneInfo, defaultdict=defaultdict,
            archive_state=SimpleNamespace(ACTIVE='active'),
            os=SimpleNamespace(environ={}), calendar_zone=calendar_zone,
            GRAPH_WINDOWS_TO_IANA={'Egypt Standard Time': 'Africa/Cairo'},
            DEFAULT_TEAMS_LOBBY_BYPASS='everyone',
            TEAMS_OFF_CALENDAR_OCCURRENCE_STATUSES={'cancelled', 'canceled', 'declined', 'deleted', 'removed'},
            AUTHORING_MODULES_TABLE='modules', GROUPS_TABLE='groups', AUTHORING_WEEKS_TABLE='weeks',
            AUTHORING_COMPONENTS_TABLE='components', LIVE_SESSIONS_TABLE='series', LIVE_SESSION_OCCURRENCES_TABLE='occurrences',
            as_json_value=lambda value, default: value or default, parse_json_value=lambda value, default: value or default,
            json_db_value=lambda value: value, active_week_rows=lambda rows: rows, active_component_rows=lambda rows: rows,
            component_builder_settings=lambda row: row['settings_json'], frontend_component_type=lambda value: value.replace('_', '-'),
            module_structure_uses_session_rows=lambda *args: False, module_stored_session_count=lambda *args: 2,
            delivery_days_per_week=lambda *args: 1, module_week_session_plan=lambda *args: [],
            module_session_clock=lambda *args: ('09:00', '11:00', 120), stored_calendar_series=lambda row: [],
            format_date=lambda value: value or '', invalidate_curriculum_cache=Mock(),
            authoring_fetch_all=self.fetch, update_authoring_rows=self.update,
            csrf_exempt=lambda fn: fn, ensure_module_authoring_tables=lambda: None,
            ensure_live_session_tracking_tables=lambda: None, resolve_authoring_catalogue_id=lambda value: value,
            resolve_stored_module_catalogue_id=lambda value: value,
            authoring_module_exists=lambda value: value == 'MOD-1', json_body=lambda request: {}, truthy=bool,
            get_authoring_structure_payload=lambda module_id: {'catalogueId': module_id},
            stamp_revision_after_write=lambda payload, module_id: {**payload, 'structureRevision': 'new-revision'},
            structure_payload_with_revision=lambda build, module_id: {**build(), 'structureRevision': 'new-revision'},
            curriculum_read_scope=lambda **kwargs: nullcontext(),
            cached_curriculum_value=lambda _key, factory, **kwargs: factory(),
            request_bypasses_curriculum_cache=lambda _request: False,
            JsonResponse=lambda data: data, json_error=lambda message, **kwargs: {'error': message, **kwargs},
            LIVE_SESSION_MEETING_SCOPE_KEY='teamsMeetingScope', LIVE_SESSION_MEETING_SCOPES=('main', 'additional'))
        names = {'clean_str', 'parse_int', 'parse_graph_datetime', 'utc_iso_value',
                 'teams_schedule_settings', 'graph_timezone_iana',
                 'live_session_row_to_component_settings', 'live_occurrence_component_settings',
                 'occurrence_local_start', 'occurrence_local_date',
                 'live_session_booked_on_module_calendar', 'module_has_booked_series', 'live_session_meeting_scope',
                 'attach_teams_meeting_to_module_weeks', 'curriculum_module_teams_meeting_restore'}
        nodes = [node for node in view_tree().body if isinstance(node, ast.FunctionDef) and node.name in names]
        self.assertEqual(len(nodes), len(names))
        exec(compile(ast.Module(body=nodes, type_ignores=[]), 'views.py', 'exec'), self.n)


    def fetch(self, table, where='', values=(), *args):
        if table in ('series', 'modules', 'weeks', 'components'):
            self.assertEqual(list(values), ['MOD-1'])
        if table == 'series':
            return [self.series]
        if table == 'occurrences':
            self.assertEqual(list(values), ['LIVE-1'])
            return self.occurrences
        if table == 'modules':
            return [{'module_catalogue_id': 'MOD-1'}]
        if table == 'weeks':
            return getattr(self, 'weeks', None) or [{'id': f'WEEK-{i}'} for i in range(2)]
        if table == 'components':
            return self.components
        self.fail('Unexpected storage access')


    def update(self, table, where, values, payload):
        self.assertEqual(table, 'components')
        self.assertEqual(where, 'id = %s')
        self.writes.append((values[0], copy.deepcopy(payload)))


    def attach(self):
        self.n['attach_teams_meeting_to_module_weeks'](
            'MOD-1', self.series, {'sessionTimeZone': 'Africa/Cairo'}, self.occurrences,
        )
        return {component_id: write['settings_json'] for component_id, write in self.writes}


    def test_moving_unbooked_content_keeps_its_original_occurrence_match(self):
        plan = [{'sessionNumber': index + 1, 'weekNumber': index + 1,
                 'date': f'2026-10-{23 + index * 7}'} for index in range(2)]
        self.n['module_week_session_plan'] = lambda *args: plan
        self.components[0]['week_id'] = 'WEEK-1'
        for index, component in enumerate(self.components):
            component['settings_json'].update(sessionScheduleWeekId=f'WEEK-{index}', sessionScheduleSlot=1)
        settings = self.attach()
        for index in range(2):
            self.assertEqual(settings[f'COMP-{index}']['teamsOccurrenceId'], f'OCC-{index}')
            self.assertEqual(settings[f'COMP-{index}']['sessionScheduleWeekId'], f'WEEK-{index}')


    def test_explicit_alignment_uses_saved_delivery_slots_after_content_moves(self):
        plan = [{'sessionNumber': index + 1, 'weekNumber': index + 1,
                 'date': f'2026-10-{23 + index * 7}'} for index in range(2)]
        self.n['module_week_session_plan'] = lambda *args: plan
        self.n['module_week_delivery_slots'] = lambda *args, **kwargs: ([[slot] for slot in plan], plan)
        self.components[0]['week_id'] = 'WEEK-1'
        for index, component in enumerate(self.components):
            component['settings_json'].update(sessionScheduleWeekId=f'WEEK-{index}', sessionScheduleSlot=1)
        self.n['attach_teams_meeting_to_module_weeks'](
            'MOD-1', self.series, {'sessionTimeZone': 'Africa/Cairo'}, self.occurrences, align_to_week_plan=True)
        settings = {component_id: payload['settings_json'] for component_id, payload in self.writes}
        self.assertEqual([settings[f'COMP-{index}']['teamsOccurrenceId'] for index in range(2)], ['OCC-0', 'OCC-1'])


if __name__ == '__main__':
    unittest.main()
