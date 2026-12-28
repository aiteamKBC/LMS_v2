"""Recordings-library contracts, without Django startup, DB writes or network."""
import ast
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import threading
import unittest
from unittest.mock import Mock
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from curriculum_api.meetings.domain.session_media_policy import artifact_metadata, teaching_exclusion, hidden_artifact_ids
from curriculum_api.session_results_policy import instant
from curriculum_api.catalogue.infrastructure.week_visibility import visible_child_sql


SOURCE = Path(__file__).resolve().parents[2] / 'meetings/api/recordings_library.py'


class DatabaseUnavailable(Exception):
    pass


class DatabaseConnectionUnavailable(DatabaseUnavailable):
    pass


class Response:
    def __init__(self, payload):
        self.payload = payload
        self.headers = {}

    def __setitem__(self, name, value):
        self.headers[name] = value


def library_namespace():
    # Match the existing direct session-results runner: load pure functions and
    # SQL constants without importing the application or its live DB settings.
    namespace = {
        'datetime': datetime, 'timedelta': timedelta, 'timezone': timezone,
        'ZoneInfo': ZoneInfo, 'ZoneInfoNotFoundError': ZoneInfoNotFoundError,
        'json': json, 'artifact_metadata': artifact_metadata, 'instant': instant, 'teaching_exclusion':teaching_exclusion,
        'threading': threading, 'visible_child_sql': visible_child_sql,
        'TIMEZONE_ALIASES': {'GMT Standard Time': 'Europe/London'},
        'DatabaseError': DatabaseUnavailable, 'JsonResponse': Response,
        'InterfaceError': DatabaseConnectionUnavailable, 'OperationalError': DatabaseConnectionUnavailable,
    }
    nodes = []
    for node in ast.parse(SOURCE.read_text(encoding='utf-8-sig')).body:
        if isinstance(node, (ast.Assign, ast.FunctionDef)):
            if isinstance(node, ast.FunctionDef):
                node.decorator_list = []
            nodes.append(node)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(SOURCE), 'exec'), namespace)
    return namespace


def recording(**overrides):
    return {
        'artifact_id': 'file-1', 'occurrence_id': 'occurrence-1',
        'series_id': 'series-1', 'session_number': 1,
        'module_catalogue_id': 'module-1', 'module_title': 'Synthetic module',
        'programme_name': 'Programme', 'cohort_name': 'Cohort', 'group_name': 'Group',
        'programme_status': 'active', 'module_archived': False,
        'scheduled_start': '2026-10-20T09:00:00Z',
        'created_datetime': '2026-10-20T09:01:00Z',
        'end_datetime': '2026-10-20T10:00:00Z',
        'series_timezone': 'Europe/London', 'archive_status': 'ready',
        'metadata': {}, **overrides,
    }


def component(**settings):
    return {
        'component_id': 'component-1', 'week_id': 'week-1',
        'module_catalogue_id': 'module-1', 'week_module_catalogue_id': 'module-1',
        'component_title': 'Synthetic lecture', 'week_title': 'Synthetic week',
        'week_number': 1, 'module_title': 'Synthetic module',
        'programme_name': 'Programme', 'cohort_name': 'Cohort', 'group_name': 'Group',
        'programme_status': 'active', 'module_archived': False,
        'settings_json': settings,
    }


class RecordingsLibraryProjectionTests(unittest.TestCase):
    def setUp(self):
        self.library = library_namespace()
        self.weeks = [{'id': 'week-1', 'module_catalogue_id': 'module-1',
                       'week_number': 1, 'title': 'Synthetic week'}]

    def build(self, rows, components=()):
        return self.library['build_library'](rows, self.weeks, components)

    def test_query_does_not_transfer_unfiltered_artifact_metadata(self):
        sql = self.library['RECORDINGS_SQL']
        # A raw metadata column regresses the slow remote read even though the
        # resulting HTTP response looks identical. Non-object legacy data may
        # still pass through the CASE expression for its established decoder.
        self.assertNotRegex(sql, r',\s*a\.metadata\s*,')
        self.assertIn("a.metadata -> 'lmsBunnyRecording'", sql)
        self.assertIn("a.metadata -> 'lmsHiddenFromLearners'", sql)
        self.assertIn('ELSE a.metadata END AS metadata', sql)

    def test_projection_preserves_provider_visibility_and_duplicate_selection(self):
        rows = [
            recording(metadata={'graphPayload': 'unused' * 1000}),
            recording(artifact_id='file-2', metadata={
                'lmsBunnyRecording': {'state': 'ready', 'videoId': 'synthetic'},
                'lmsHiddenFromLearners': True, 'graphPayload': 'unused' * 1000,
            }),
        ]
        projected = deepcopy(rows)
        for row in projected:
            row['metadata'] = {name: row['metadata'].get(name) for name in (
                'lmsBunnyRecording', 'lmsHiddenFromLearners')}
        self.assertEqual(self.build(rows), self.build(projected))
        items = self.build(projected)['deliveries'][0]['weeks'][0]['recordings']
        self.assertEqual(items[0]['state'], 'ready')
        self.assertNotIn('playbackProvider', items[0])
        self.assertEqual(items[1]['playbackProvider'], 'bunny')
        self.assertTrue(items[1]['hiddenFromLearners'])
        for row in rows:
            row['call_id'] = 'same-call'
            row['content_correlation_id'] = 'same-content'
        item = self.build(rows)['deliveries'][0]['weeks'][0]['recordings'][0]
        self.assertEqual((item['id'], item['duplicateCount']), ('file-2', 1))
        self.assertEqual((item['playbackProvider'], item['state']), ('bunny', 'ready'))

    def test_empty_provider_object_preserves_azure_routing_before_cutover(self):
        for metadata in ({}, {'lmsBunnyRecording': {}}, {'lmsBunnyRecording': None}):
            with self.subTest(metadata=metadata):
                item = self.build([recording(metadata=metadata)])['deliveries'][0]['weeks'][0]['recordings'][0]
                self.assertNotIn('playbackProvider', item)
                self.assertEqual(item['state'], 'ready')

    def test_legacy_json_strings_keep_visibility_provider_and_week(self):
        row = recording(metadata=json.dumps({
            'lmsBunnyRecording': {'state': 'failed'}, 'lmsHiddenFromLearners': True,
        }))
        card = component(teamsOccurrenceId='occurrence-1')
        card['settings_json'] = json.dumps(card['settings_json'])
        week = self.build([row], [card])['deliveries'][0]['weeks'][0]
        self.assertEqual(week['weekId'], 'week-1')
        item = week['recordings'][0]
        self.assertEqual((item['playbackProvider'], item['state']), ('bunny', 'failed'))
        self.assertTrue(item['hiddenFromLearners'])

    def test_sparse_settings_preserve_explicit_recording_ownership(self):
        dense = component(teamsOccurrenceId='occurrence-1', teamsLiveSessionId=None,
                          teamsSessionNumber=None, extraTeamsLiveSessionId=None,
                          recordingSeriesId=None, recordingDate=None)
        sparse = deepcopy(dense)
        sparse['settings_json'] = {'teamsOccurrenceId': 'occurrence-1'}
        self.assertEqual(self.build([recording()], [dense]), self.build([recording()], [sparse]))
        self.assertEqual(self.build([recording()], [sparse])['deliveries'][0]['weeks'][0]['weekId'], 'week-1')

    def test_sparse_calendar_settings_preserve_attention_titles_and_authored_instants(self):
        dense = component(teamsOccurrenceId='occurrence-1', teamsLiveSessionId=None,
                          teamsSessionNumber=None, extraTeamsLiveSessionId=None,
                          sessionDateTimeUtc=None, teamsStartDateTimeUtc=None,
                          sessionDate=None, sessionTime=None, sessionTimeZone=None,
                          durationMinutes=None, teamsDurationMinutes=None)
        authored = component(sessionDate='2026-10-25', sessionTime='10:00',
                             sessionTimeZone='Europe/London', durationMinutes=60,
                             teamsOccurrenceId=None, teamsLiveSessionId=None)
        authored['component_id'] = 'authored-2'
        dense_rows = [dense, authored]
        sparse_rows = deepcopy(dense_rows)
        for row in sparse_rows:
            row['settings_json'] = {key: value for key, value in row['settings_json'].items() if value is not None}
        occurrence = {
            'id': 'occurrence-1', 'live_session_id': 'series-1', 'session_number': 1,
            'module_catalogue_id': 'module-1', 'scheduled_start': '2026-10-20T09:00:00Z',
            'scheduled_end': '2026-10-20T10:00:00Z', 'status': 'scheduled',
            'job_state': 'completed', 'job_finished_at': '2026-10-21T10:00:00Z',
        }
        now = datetime(2026, 10, 26, tzinfo=timezone.utc)
        for name in ('calendar_sessions', 'attention_by_module'):
            with self.subTest(function=name):
                dense_result = self.library[name](dense_rows, [occurrence], now)
                sparse_result = self.library[name](sparse_rows, [occurrence], now)
                if name == 'attention_by_module':
                    # Its internal row retains the SQL input; compare the API
                    # projection, which consumes only the delivery descriptors.
                    dense_result = self.library['build_library']([], [], [], dense_result)
                    sparse_result = self.library['build_library']([], [], [], sparse_result)
                self.assertEqual(dense_result, sparse_result)
        sessions = self.library['calendar_sessions'](sparse_rows, [occurrence], now)
        self.assertEqual(sessions[0]['displayWeekTitle'], 'Synthetic week')
        self.assertEqual(sessions[1]['startsAt'], '2026-10-25T10:00:00Z')
        self.assertEqual(sessions[1]['endsAt'], '2026-10-25T11:00:00Z')

    def test_calendar_read_failure_keeps_recordings_and_reports_partial_result(self):
        self.library['read'] = Mock(side_effect=[
            DatabaseUnavailable(), [], [recording()], self.weeks, [], DatabaseUnavailable(),
        ])
        response = self.library['recordings_library'](None)
        self.assertEqual(response.payload['recordingCount'], 1)
        self.assertFalse(response.payload['attentionChecked'])
        self.assertFalse(response.payload['calendarAvailable'])
        self.assertEqual(response.headers['Cache-Control'], 'private, no-store')

    def test_component_views_keep_separate_membership_and_original_sort_ranks(self):
        rows = [
            {'component_id': 'a', 'recording_owner': True, 'calendar_component': True,
             'owner_order': 5, 'attention_order': 1},
            {'component_id': 'b', 'recording_owner': True, 'attention_component': True,
             'owner_order': 2, 'attention_order': 4},
            {'component_id': 'c', 'attention_component': True, 'calendar_component': True,
             'owner_order': 3, 'attention_order': 2},
        ]
        views = self.library['component_views'](rows)
        self.assertEqual([[row['component_id'] for row in view] for view in views],
                         [['b', 'a'], ['c', 'b'], ['a', 'c']])

    def test_compact_settings_preserve_recording_ownership_and_calendar(self):
        card = component(teamsOccurrenceId='occurrence-1', teamsLiveSessionId='series-1',
                         teamsSessionNumber=0, sessionDate='2026-10-25', sessionTime='10:00',
                         sessionTimeZone='Europe/London', durationMinutes=60)
        packed = {**card, 'settings_json': None, 'settings_values': [
            card['settings_json'].get(key) for key in self.library['COMPONENT_SETTING_KEYS']]}
        original = deepcopy(packed)
        expanded = self.library['expand_component_settings']([packed])
        self.assertEqual(self.build([recording()], [card]), self.build([recording()], expanded))
        self.assertEqual(self.library['calendar_sessions']([card], []),
                         self.library['calendar_sessions'](expanded, []))
        self.assertEqual(expanded[0]['settings_json']['teamsSessionNumber'], 0)
        self.assertEqual(packed, original)
        self.assertNotIn('settings_values', expanded[0])
        # The fallback query uses Django's raw JSONB text loader.
        text_packed = {**packed, 'settings_values': json.dumps(packed['settings_values'])}
        self.assertEqual(self.library['expand_component_settings']([text_packed]), expanded)

    def test_compact_projection_does_not_reinterpret_legacy_arrays_or_strings(self):
        for value in (["occurrence-1", "series-1"], json.dumps({'teamsOccurrenceId': 'occurrence-1'}),
                      None, 5, False):
            with self.subTest(value=value):
                card = {**component(), 'settings_json': value}
                expanded = self.library['expand_component_settings']([{**card, 'settings_values': None}])
                self.assertEqual(expanded, [card])
                self.assertEqual(self.build([recording()], [card]), self.build([recording()], expanded))

    def test_series_links_restore_each_occurrence_and_keep_overrides_and_input_order(self):
        rows = [
            {'live_session_id': 'a', 'join_url': None, 'series_join_url': None},
            {'live_session_id': 'b', 'join_url': 'https://example.test/override', 'series_join_url': None},
            {'live_session_id': 'a', 'join_url': ' ', 'series_join_url': 'https://example.test/a'},
            {'live_session_id': 'b', 'join_url': None, 'series_join_url': 'https://example.test/b'},
            {'live_session_id': 'empty', 'join_url': None, 'series_join_url': ''},
            {'live_session_id': 'missing', 'join_url': None, 'series_join_url': None},
        ]
        original = deepcopy(rows)
        expanded = self.library['expand_occurrence_links'](rows)
        self.assertEqual([row['join_url'] for row in expanded],
                         ['https://example.test/a', 'https://example.test/override', ' ',
                          'https://example.test/b', '', None])
        self.assertEqual([row['live_session_id'] for row in expanded], [row['live_session_id'] for row in rows])
        self.assertEqual(rows, original)
        self.assertTrue(all('series_join_url' not in row for row in expanded))

    def test_module_labels_are_scoped_to_module_id_and_do_not_mutate_inputs(self):
        rows = [{'module_catalogue_id': 'module-1'}, {'module_catalogue_id': 'module-2'},
                {'module_catalogue_id': 'missing'}]
        modules = {'module-1': {'title': 'First', 'group_name': 'Group A', 'status': 'archived'},
                   'module-2': {'title': 'Second', 'group_name': 'Group B'}}
        original = deepcopy(rows)
        result = self.library['module_details'](rows, modules)
        self.assertEqual([row['module_title'] for row in result], ['First', 'Second', None])
        self.assertEqual([row['group_name'] for row in result], ['Group A', 'Group B', None])
        self.assertEqual([row['module_archived'] for row in result], [True, False, False])
        self.assertEqual(rows, original)

    def test_endpoint_reads_component_facts_once_and_keeps_complete_payload(self):
        module = {'module_catalogue_id': 'module-1', 'title': 'Synthetic module',
                  'programme_name': 'Programme', 'cohort_name': 'Cohort', 'group_name': 'Group',
                  'programme_status': 'active'}
        card = {**component(teamsOccurrenceId='occurrence-1'), 'recording_owner': True,
                'attention_component': True, 'calendar_component': True,
                'owner_order': 1, 'attention_order': 1}
        card['settings_values'] = [card['settings_json'].get(key) for key in self.library['COMPONENT_SETTING_KEYS']]
        card['settings_json'] = None
        occurrence = {'id': 'occurrence-1', 'module_catalogue_id': 'module-1',
                      'live_session_id': 'series-1', 'session_number': 1,
                      'scheduled_start': '2026-10-20T09:00:00Z',
                      'scheduled_end': '2026-10-20T10:00:00Z',
                      'join_url': None, 'series_join_url': 'https://example.test/meeting'}
        read = self.library['read'] = Mock(side_effect=[
            DatabaseUnavailable(), [module], [recording()], self.weeks, [card], [occurrence],
        ])
        response = self.library['recordings_library'](None)
        self.assertEqual(read.call_count, 6)
        self.assertEqual(read.call_args_list[4].args,
                         (self.library['LIBRARY_COMPONENTS_SQL'], [['module-1']]))
        self.assertTrue(response.payload['calendarAvailable'])
        self.assertTrue(response.payload['attentionChecked'])
        self.assertEqual(response.payload['recordingCount'], 1)
        session = response.payload['sessions'][0]
        self.assertEqual((session['moduleId'], session['group'], session['displayWeekTitle']),
                         ('module-1', 'Group', 'Synthetic week'))
        self.assertEqual(session['joinUrl'], 'https://example.test/meeting')

    def test_shared_component_failure_falls_back_without_claiming_calendar_success(self):
        read = self.library['read'] = Mock(side_effect=[
            DatabaseUnavailable(), [], [recording()], self.weeks, DatabaseUnavailable(), [],
        ])
        response = self.library['recordings_library'](None)
        self.assertEqual(read.call_count, 6)
        self.assertEqual(read.call_args_list[-1].args,
                         (self.library['LIVE_COMPONENTS_SQL'], [['module-1']]))
        self.assertEqual(response.payload['recordingCount'], 1)
        self.assertFalse(response.payload['calendarAvailable'])
        self.assertFalse(response.payload['attentionChecked'])

    def test_empty_library_skips_week_read_and_still_checks_calendar(self):
        read = self.library['read'] = Mock(side_effect=[DatabaseUnavailable(), [], [], [], []])
        payload = self.library['recordings_library'](None).payload
        self.assertEqual(read.call_count, 5)
        self.assertEqual(payload['recordingCount'], 0)
        self.assertEqual(payload['sessions'], [])
        self.assertTrue(payload['calendarAvailable'])

    def test_snapshot_matches_fallback_payload_with_one_database_read(self):
        module = {'module_catalogue_id': 'module-1', 'title': 'Synthetic module',
                  'programme_name': 'Programme', 'cohort_name': 'Cohort', 'group_name': 'Group',
                  'programme_status': 'active'}
        card = {**component(teamsOccurrenceId='occurrence-1'), 'recording_owner': True,
                'attention_component': True, 'calendar_component': True,
                'owner_order': 1, 'attention_order': 1}
        occurrence = {'id': 'occurrence-1', 'module_catalogue_id': 'module-1',
                      'live_session_id': 'series-1', 'session_number': 1,
                      'scheduled_start': '2026-10-20T09:00:00Z',
                      'scheduled_end': '2026-10-20T10:00:00Z',
                      'status': 'completed', 'series_status': 'active', 'job_state': 'complete',
                      'job_finished_at': '2026-10-21T10:00:00Z',
                      'join_url': None, 'series_join_url': 'https://example.test/meeting'}
        # Include every selected column, including SQL nulls and legacy JSON.
        datasets = {'modules': [module], 'recordings': [recording()], 'weeks': self.weeks,
                    'components': [card], 'occurrences': [occurrence]}
        complete = {name: [{key: row.get(key) for key in spec[1]} for row in datasets[name]]
                    for name, spec in self.library['LIBRARY_DATASETS'].items()}
        packed = [{'source': name, 'version': 'version-' + name,
                   'rows': [[row[key] for key in spec[1]] for row in complete[name]]}
                  for name, spec in self.library['LIBRARY_DATASETS'].items()]
        original = deepcopy(packed)
        self.library['read'] = Mock(side_effect=[DatabaseUnavailable(), complete['modules'],
            complete['recordings'], complete['weeks'], complete['components'], complete['occurrences']])
        fallback = self.library['recordings_library'](None)
        read = self.library['read'] = Mock(return_value=packed)
        snapshot = self.library['recordings_library'](None)
        read.assert_called_once_with(self.library['LIBRARY_VALIDATED_SNAPSHOT_SQL'], ['{}'])
        self.assertEqual(snapshot.payload, fallback.payload)
        self.assertEqual(snapshot.headers, fallback.headers)
        self.assertEqual(packed, original)

    def test_empty_snapshot_keeps_calendar_and_recording_checks_complete(self):
        self.library['read'] = Mock(return_value=[{'source': name, 'version': 'empty', 'rows': []}
                                                  for name in self.library['LIBRARY_DATASETS']])
        response = self.library['recordings_library'](None)
        self.assertEqual(response.payload['recordingCount'], 0)
        self.assertEqual(response.payload['sessions'], [])
        self.assertTrue(response.payload['calendarAvailable'])
        self.assertTrue(response.payload['attentionChecked'])
        self.assertEqual(self.library['read'].call_count, 1)

    def test_connection_failure_does_not_repeat_the_database_timeout(self):
        read = self.library['read'] = Mock(side_effect=DatabaseConnectionUnavailable())
        failure = Response({'error': 'Saved results are unavailable.'})
        self.library['unavailable'] = Mock(return_value=failure)
        self.assertIs(self.library['recordings_library'](None), failure)
        read.assert_called_once_with(self.library['LIBRARY_VALIDATED_SNAPSHOT_SQL'], ['{}'])

    def snapshot_rows(self, datasets=None, versions=None):
        datasets, versions = datasets or {}, versions or {}
        return [{'source': name, 'version': versions.get(name, 'version-' + name),
                 'rows': [[row.get(key) for key in spec[1]] for row in datasets.get(name, [])]}
                for name, spec in self.library['LIBRARY_DATASETS'].items()]

    def test_unchanged_data_requires_fresh_database_validation_and_keeps_payload(self):
        rows = self.snapshot_rows({'recordings': [recording()], 'weeks': self.weeks})
        read = self.library['read'] = Mock(return_value=rows)
        first = self.library['recordings_library'](None)
        read.return_value = [{**row, 'rows': None} for row in rows]
        second = self.library['recordings_library'](None)
        self.assertEqual(second.payload, first.payload)
        self.assertEqual(second.headers, first.headers)
        self.assertEqual(read.call_count, 2)
        sent = json.loads(read.call_args.args[1][0])
        self.assertEqual(sent, {row['source']: row['version'] for row in rows})

    def test_changed_dataset_replaces_only_its_matching_content(self):
        rows = self.snapshot_rows({'modules': [{'module_catalogue_id': 'module-1', 'title': 'Before'}],
                                   'recordings': [recording()], 'weeks': self.weeks})
        read = self.library['read'] = Mock(return_value=rows)
        self.library['recordings_library'](None)
        changed = self.snapshot_rows({'modules': [{'module_catalogue_id': 'module-1', 'title': 'After'}]},
                                     {'modules': 'changed-module'})
        read.return_value = [row if row['source'] == 'modules' else {**row, 'rows': None}
                             for row in changed]
        result = self.library['recordings_library'](None).payload
        self.assertEqual(result['modules'][0]['title'], 'After')
        self.assertEqual(result['recordingCount'], 1)
        cached = self.library['_library_snapshot_cache']
        self.assertEqual(cached['modules'][0], 'changed-module')
        self.assertEqual(cached['recordings'][0], 'version-recordings')

    def test_each_response_owns_nested_metadata_and_settings(self):
        rows = self.snapshot_rows({'recordings': [recording(metadata={'nested': {'value': 'original'}})],
                                   'components': [{'component_id': 'one', 'settings_values': [['original']]}]})
        read = self.library['read'] = Mock(return_value=rows)
        first = self.library['read_library_snapshot']()
        first['recordings'][0]['metadata']['nested']['value'] = 'changed'
        first['components'][0]['settings_values'][0].append('changed')
        read.return_value = [{**row, 'rows': None} for row in rows]
        second = self.library['read_library_snapshot']()
        self.assertEqual(second['recordings'][0]['metadata']['nested']['value'], 'original')
        self.assertEqual(second['components'][0]['settings_values'], [['original']])

    def test_validated_rows_still_recompute_time_dependent_session_status(self):
        occurrence = {'id': 'occurrence-1', 'module_catalogue_id': 'module-1',
                      'live_session_id': 'series-1', 'session_number': 1,
                      'scheduled_start': '2026-10-20T09:00:00Z',
                      'scheduled_end': '2026-10-20T10:00:00Z', 'status': 'completed',
                      'series_status': 'active', 'job_state': 'complete',
                      'job_finished_at': '2026-10-20T12:01:00Z'}
        rows = self.snapshot_rows({'occurrences': [occurrence]})
        read = self.library['read'] = Mock(return_value=rows)
        class Clock(datetime):
            current = datetime(2026, 10, 20, 11, tzinfo=timezone.utc)
            @classmethod
            def now(cls, tz=None):
                return cls.current
        self.library['datetime'] = Clock
        first = self.library['recordings_library'](None).payload
        read.return_value = [{**row, 'rows': None} for row in rows]
        Clock.current = datetime(2026, 10, 20, 13, tzinfo=timezone.utc)
        second = self.library['recordings_library'](None).payload
        self.assertIsNone(first['sessions'][0]['attentionStatus'])
        self.assertEqual(second['sessions'][0]['attentionStatus'], 'notRecorded')

    def test_concurrent_cache_replacement_does_not_mix_snapshots(self):
        rows = self.snapshot_rows({'modules': [{'module_catalogue_id': 'module-1', 'title': 'Original'}]})
        read = self.library['read'] = Mock(return_value=rows)
        self.library['read_library_snapshot']()
        def concurrent_request(*args):
            # Another request publishes a newer snapshot during this DB read.
            self.library['_library_snapshot_cache']['modules'] = ('newer', '[]')
            return [{**row, 'rows': None} for row in rows]
        read.side_effect = concurrent_request
        result = self.library['read_library_snapshot']()
        self.assertEqual(result['modules'][0]['title'], 'Original')

    def test_warm_cache_is_not_served_when_the_database_is_unavailable(self):
        read = self.library['read'] = Mock(return_value=self.snapshot_rows())
        self.library['read_library_snapshot']()
        read.side_effect = DatabaseConnectionUnavailable()
        failure = Response({'error': 'Saved results are unavailable.'})
        self.library['unavailable'] = Mock(return_value=failure)
        self.assertIs(self.library['recordings_library'](None), failure)
        self.assertEqual(read.call_count, 2)

    def test_oversized_dataset_is_read_normally_and_not_retained(self):
        self.library['SNAPSHOT_CACHE_DATASET_BYTES'] = 20
        rows = self.snapshot_rows({'modules': [{'module_catalogue_id': 'module-1', 'title': 'Long title'}]})
        read = self.library['read'] = Mock(return_value=rows)
        self.assertEqual(self.library['read_library_snapshot']()['modules'][0]['title'], 'Long title')
        self.assertNotIn('modules', self.library['_library_snapshot_cache'])
        self.library['read_library_snapshot']()
        self.assertNotIn('modules', json.loads(read.call_args.args[1][0]))

    def test_unvalidated_or_incomplete_result_never_populates_cache(self):
        for rows in ([{'source': 'modules', 'version': 'unknown', 'rows': None}],
                     self.snapshot_rows()[:-1]):
            with self.subTest(rows=len(rows)):
                self.library['read'] = Mock(return_value=rows)
                with self.assertRaises(DatabaseUnavailable):
                    self.library['read_library_snapshot']()
                self.assertEqual(self.library['_library_snapshot_cache'], {})

    def test_snapshot_decoder_preserves_nulls_false_zero_and_row_order(self):
        columns = self.library['LIBRARY_DATASETS']['components'][1]
        rows = [{key: None for key in columns}, {key: None for key in columns}]
        rows[0].update(component_id='b', settings_values=[0, False, '', None], recording_owner=False)
        rows[1].update(component_id='a', settings_json='{"legacy":true}', week_title='Week')
        packed = [{'source': 'components', 'rows': [[row[key] for key in columns] for row in rows]}]
        self.assertEqual(self.library['library_snapshot'](packed)['components'], rows)
        packed[0]['rows'] = json.dumps(packed[0]['rows'])
        self.assertEqual(self.library['library_snapshot'](packed)['components'], rows)




class PrelectureProjectionTests(unittest.TestCase):
    def test_reviewed_notice_is_hidden_and_does_not_claim_delivery(self):
        import uuid
        payload = {'state':'excluded', 'videoId':'', 'importId':str(uuid.uuid4()),
                   'teachingExclusion':'cancellation_notice', 'sourceSha256':'a'*64}
        row = recording(metadata={'lmsBunnyRecording':payload, 'lmsHiddenFromLearners':True})
        result = library_namespace()['build_library']([row], [], [])
        item = result['deliveries'][0]['weeks'][0]['recordings'][0]
        self.assertEqual(item['teachingExclusion'], 'cancellation_notice')
        self.assertTrue(item['hiddenFromLearners'])
        self.assertNotEqual(item['state'], 'ready')
        notice = {'id':'N', 'artifact_type':'recording', 'metadata':row['metadata'], 'call_id':'C'}
        transcript = {'id':'T', 'artifact_type':'transcript', 'metadata':{}, 'call_id':'C'}
        self.assertEqual(hidden_artifact_ids([notice, transcript]), {'N', 'T'})
        payload['teachingExclusion'] = 'unknown'
        self.assertIsNone(teaching_exclusion({'metadata':{'lmsBunnyRecording':payload}}))

    def test_reviewed_intro_has_an_explicit_exclusion_not_fake_readiness(self):
        import uuid
        payload={'state':'excluded','videoId':'','importId':str(uuid.uuid4()),
                 'teachingExclusion':'before_verified_teaching','sourceSha256':'a'*64}
        row=recording(metadata={'lmsBunnyRecording':payload},archive_status='excluded')
        library=library_namespace()
        result=library['build_library']([row],[],[])
        item=result['deliveries'][0]['weeks'][0]['recordings'][0]
        self.assertEqual(item['teachingExclusion'],'before_verified_teaching')
        self.assertNotEqual(item['state'],'ready')
        self.assertEqual(result['recordingCount'],1)

    def test_reviewed_intro_does_not_hide_the_shared_lecture_transcript(self):
        import uuid
        payload={'state':'excluded','videoId':'','importId':str(uuid.uuid4()),
                 'teachingExclusion':'before_verified_teaching','sourceSha256':'a'*64}
        intro={'id':'INTRO','artifact_type':'recording','metadata':{'lmsBunnyRecording':payload},'call_id':'CALL'}
        main={'id':'MAIN','artifact_type':'recording','metadata':{},'call_id':'CALL'}
        transcript={'id':'TEXT','artifact_type':'transcript','metadata':{},'call_id':'CALL'}
        self.assertEqual(hidden_artifact_ids([intro,main,transcript]),{'INTRO'})
        intro['metadata']['lmsBunnyRecording'].pop('sourceSha256')
        self.assertEqual(hidden_artifact_ids([intro,main,transcript]),set())

if __name__ == '__main__':
    unittest.main()
