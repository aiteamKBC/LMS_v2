"""Direct regression runner: stdlib/AST only; no Django setup, DB or network."""
import ast
import copy
import functools
import hashlib
import httpx
import json
import logging
import os
import re
import tempfile
import uuid
import sys
import types
import unittest
from collections import defaultdict
from contextlib import contextmanager, nullcontext
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).parents[2]
package = types.ModuleType('curriculum_api')
package.__path__ = [str(ROOT)]
sys.modules.setdefault('curriculum_api', package)
from curriculum_api.session_results_policy import (attendance_display_name, attendance_name_key, attendance_seconds, evidence_seconds, session_roster,
    attendance_csv, archive_prefix, transcript_text, instant, session_runs)
from curriculum_api.attendance_link_policy import apply_reviewed_identities, identity_key, link_specs, record_key, unmatched_roster, attendance_bot, series_identity_emails
from curriculum_api.meetings.domain.session_graph import collection
from curriculum_api.meetings.infrastructure.session_transfer_progress import byte_count
from curriculum_api.meetings.domain.session_media_policy import (hidden_artifact_ids, recordings_for_transcript,
    recording_transcript_links, transcript_timing_ready, artifact_metadata, active_artifacts)
from curriculum_api.catalogue.infrastructure.canonical_read_sql import current_status_sql
from curriculum_api.catalogue.infrastructure.week_visibility import visible_child_sql, visible_week_sql


def functions(path, names, namespace):
    if path == ROOT / 'views.py':
        from curriculum_api.meetings.tests.source_loader import load_current_functions
        load_current_functions(names, namespace)
        return
    tree = ast.parse(path.read_text(encoding='utf-8-sig'))
    nodes = [node for node in tree.body
             if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name in names]
    assert len(nodes) == len(names), (path, names)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), 'exec'), namespace)


class Response(dict):
    def __init__(self, data=None, status=200, **kwargs):
        super().__init__(data if isinstance(data, dict) else {})
        self.status_code = status
        self.content = data


class AlternativeRecoveryMatchingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ns = {'defaultdict': defaultdict, 're': re, 'INACTIVE_STATUSES': {
            'cancelled', 'canceled', 'deleted', 'failed', 'superseded',
        }}
        source = ROOT.parent / 'learner_api' / 'alternative_recovery.py'
        tree = ast.parse(source.read_text(encoding='utf-8'))
        suffix = next(node for node in tree.body if isinstance(node, ast.Assign)
                      and any(isinstance(target, ast.Name) and target.id == '_WEEKDAY_SUFFIX'
                              for target in node.targets))
        exec(compile(ast.Module(body=[suffix], type_ignores=[]), str(source), 'exec'), cls.ns)
        functions(source, {
            '_active', '_module_key', '_matching_alternative_series',
        }, cls.ns)

    @staticmethod
    def row(**values):
        return types.SimpleNamespace(**values)

    def test_matches_same_module_title_in_other_group_only(self):
        original_module = self.row(module_catalogue_id='MOD-A', group_id='GROUP-FRI',
                                   title='Aya  Module')
        original_series = self.row(id='LIVE-FRI', module_catalogue_id='MOD-A',
                                   module_title='Aya Module', status='active')
        wednesday_module = self.row(module_catalogue_id='MOD-B', group_id='GROUP-WED',
                                    title='  aya module COPY ')
        unrelated_module = self.row(module_catalogue_id='MOD-C', group_id='GROUP-WED',
                                    title='Test-cover')
        wrong_same_group = self.row(module_catalogue_id='MOD-D', group_id='GROUP-FRI',
                                    title='Aya Module')
        sessions = [
            original_series,
            self.row(id='LIVE-WED', module_catalogue_id='MOD-B', status='active'),
            self.row(id='LIVE-UNRELATED', module_catalogue_id='MOD-C', status='active'),
            self.row(id='LIVE-SAME-GROUP', module_catalogue_id='MOD-D', status='active'),
        ]

        result = self.ns['_matching_alternative_series'](
            original_series, original_module,
            [original_module, wednesday_module, unrelated_module, wrong_same_group],
            sessions,
        )

        self.assertEqual(set(result), {'GROUP-WED'})
        self.assertEqual(result['GROUP-WED'][0].module_catalogue_id, 'MOD-B')
        self.assertEqual(result['GROUP-WED'][1].id, 'LIVE-WED')

    def test_copy_suffix_is_removed_only_at_the_end(self):
        module_key = self.ns['_module_key']

        self.assertEqual(module_key('Aya  Modual copy'), module_key('aya modual'))
        self.assertEqual(module_key('Copy skills'), 'copy skills')

    def test_rejects_ambiguous_series_for_the_same_module_delivery(self):
        original_module = self.row(module_catalogue_id='MOD-A', group_id='GROUP-FRI', title='Module')
        original_series = self.row(id='LIVE-FRI', module_catalogue_id='MOD-A',
                                   module_title='Module', status='active')
        candidate = self.row(module_catalogue_id='MOD-B', group_id='GROUP-WED', title='Module')
        sessions = [
            original_series,
            self.row(id='LIVE-WED-1', module_catalogue_id='MOD-B', status='active'),
            self.row(id='LIVE-WED-2', module_catalogue_id='MOD-B', status='active'),
        ]

        result = self.ns['_matching_alternative_series'](
            original_series, original_module, [original_module, candidate], sessions,
        )

        self.assertEqual(result, {})


class ModuleCalendarLinkingTests(unittest.TestCase):
    def setUp(self):
        self.updates = []
        self.ns = {
            'LIVE_SESSIONS_TABLE': 'curriculum.live_sessions',
            'datetime': types.SimpleNamespace(utcnow=lambda: 'NOW'),
            'ensure_live_sessions_table': lambda: None,
            'clean_str': lambda value: str(value or '').strip(),
            'update_authoring_rows': lambda *args: self.updates.append(args),
        }
        functions(ROOT / 'views.py', {'link_live_session_series_to_module'}, self.ns)

    def test_full_structure_does_not_reparent_calendar_from_delivery_metadata(self):
        self.ns['link_live_session_series_to_module']('MOD-COPY', {
            'weekStructure': [{'components': []}],
            'deliveryMetadata': {'teamsLiveSessionId': 'LIVE-SOURCE'},
        })

        self.assertEqual(self.updates, [])

    def test_full_structure_links_calendar_named_by_live_component(self):
        self.ns['link_live_session_series_to_module']('MOD-COPY', {
            'weekStructure': [{'components': [{
                'settings': {'teamsLiveSessionId': 'LIVE-COPY'},
            }]}],
            'deliveryMetadata': {'teamsLiveSessionId': 'LIVE-SOURCE'},
        })

        self.assertEqual(len(self.updates), 1)
        self.assertEqual(self.updates[0][2], ['LIVE-COPY', 'MOD-COPY'])
        self.assertIn('module_catalogue_id IS NULL', self.updates[0][1])
        self.assertIn('module_catalogue_id = %s', self.updates[0][1])

    def test_legacy_partial_save_keeps_metadata_fallback(self):
        self.ns['link_live_session_series_to_module']('MOD-LEGACY', {
            'deliveryMetadata': {'teamsLiveSessionId': 'LIVE-LEGACY'},
        })

        self.assertEqual(len(self.updates), 1)
        self.assertEqual(self.updates[0][2], ['LIVE-LEGACY', 'MOD-LEGACY'])


def visit(start, end):
    return {'joinDateTime': f'2026-09-16T09:{start}Z', 'leaveDateTime': f'2026-09-16T09:{end}Z'}


class AuthoringIdentityTests(unittest.TestCase):
    def setUp(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location('settings_parity_support', Path(__file__).parents[2] / 'catalogue/tests/parity/test_component_settings_standalone.py')
        support = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(support)
        self.ns = support.contract()
        self.normalize = self.ns['normalise_component_settings_payload']
        self.tracking = {'teamsLiveSessionId': 'S1', 'teamsOccurrenceId': 'O6', 'teamsSessionNumber': 6,
            'teamsOnlineMeetingId': 'MEETING-1', 'teamsMeetingUrl': 'https://teams.microsoft.com/meet/example',
            'teamsWebLink': 'https://outlook.office.com/calendar/item/example',
            'teamsStartDateTimeUtc': '2026-10-29T09:00:00Z', 'teamsDurationMinutes': 90,
            'sessionDay': 'Thursday', 'sessionRescheduled': True,
            'liveSessionLinkOverride': 'https://teams.microsoft.com/meet/replacement'}

    def test_save_retains_exact_occurrence_and_shifted_calendar_fields(self):
        for kind in ('live-session', 'live_session'):
            with self.subTest(kind=kind):
                saved = self.normalize(kind, self.tracking)
                saved = self.normalize(kind, saved)
                self.assertEqual({key: saved.get(key) for key in self.tracking}, self.tracking)
                self.assertTrue(set(saved).issubset(self.ns['allowed_component_setting_keys'](kind)))
                self.assertNotIn('legacySettings', saved)

    def test_previous_legacy_identity_is_recovered_without_changing_other_fields(self):
        saved = self.normalize('live-session', {'legacySettings': json.dumps(self.tracking),
            'teamsAttendees': ['learner@example.invalid'], 'teamsRecording': 'record-transcribe',
            'teamsLobbyBypass': 'organizer', 'preparationInstructions': 'Read the material'})
        self.assertEqual({key: saved.get(key) for key in self.tracking}, self.tracking)
        self.assertEqual(saved['teamsAttendees'], ['learner@example.invalid'])
        self.assertEqual(saved['teamsRecording'], 'record-transcribe')
        self.assertEqual(saved['teamsLobbyBypass'], 'organizer')
        self.assertEqual(saved['preparationInstructions'], 'Read the material')

    def test_explicit_clear_wins_and_missing_identity_is_not_invented(self):
        saved = self.normalize('live-session', {'teamsSessionNumber': '', 'teamsOccurrenceId': '',
            'legacySettings': json.dumps(self.tracking)})
        self.assertEqual(saved['teamsSessionNumber'], '')
        self.assertEqual(saved['teamsOccurrenceId'], '')
        self.assertNotIn('teamsSessionNumber', self.normalize('live-session', {}))

    def test_other_component_types_do_not_acquire_session_identity(self):
        saved = self.normalize('reading', {'legacySettings': json.dumps(self.tracking)})
        self.assertNotIn('teamsSessionNumber', saved)
        self.assertEqual(json.loads(saved['legacySettings']), self.tracking)


class EvidenceTests(unittest.TestCase):
    def test_duration_only_presence_survives_a_short_interval_record(self):
        detailed = {'email': ' A@EXAMPLE.INVALID ', 'intervals': [visit('00:00', '01:00')]}
        duration_only = {'email': 'a@example.invalid', 'total_attendance_seconds': 240}
        for records in ([detailed, duration_only], [duration_only, detailed]):
            with self.subTest(records=records):
                rows = session_roster(['a@example.invalid'], records, complete=True)
                self.assertEqual(len(rows), 1)
                self.assertEqual((rows[0]['attendance'], rows[0]['seconds']), (1, 240))

    def test_mixed_evidence_does_not_sum_unknown_overlaps_or_replace_valid_intervals(self):
        detailed = {'intervals': [visit('00:00', '02:00')], 'total_attendance_seconds': 999}
        self.assertEqual(evidence_seconds([detailed, {'total_attendance_seconds': 120}]), 120)
        self.assertEqual(evidence_seconds([detailed, {'total_attendance_seconds': 240}]), 240)
        self.assertEqual(evidence_seconds([detailed, {
            'intervals': [{'joinDateTime': 'invalid', 'leaveDateTime': 'invalid'}],
            'total_attendance_seconds': 240,
        }]), 240)

    def test_threshold(self):
        for seconds, expected in [(0, 0), (179, 0), (180, 0), (181, 1), (10000, 1)]:
            with self.subTest(seconds=seconds):
                row = session_roster(['a@example.invalid'], [{'email': 'a@example.invalid', 'total_attendance_seconds': seconds}], complete=True)[0]
                self.assertEqual(row['attendance'], expected)

    def test_reconnects_add_and_overlap_does_not(self):
        self.assertEqual(attendance_seconds([visit('00:00', '02:00'), visit('01:00', '03:00'), visit('04:00', '05:00')]), 240)

    def test_multiple_devices_and_duplicate_report(self):
        records = [{'intervals': [visit('00:00', '02:00')]}, {'intervals': [visit('01:00', '03:00')]}]
        self.assertEqual(evidence_seconds(records + records), 180)

    def test_invalid_negative_intervals_do_not_count(self):
        self.assertEqual(attendance_seconds([{}, visit('02:00', '01:00'), None]), 0)

    def test_timezone_instants_union(self):
        self.assertEqual(attendance_seconds([{'joinDateTime': '2026-09-16T10:00:00+01:00', 'leaveDateTime': '2026-09-16T09:03:01Z'}]), 181)

    def test_duration_fallback_does_not_double_count(self):
        self.assertEqual(evidence_seconds([{'total_attendance_seconds': 120}] * 2), 120)

    def test_missing_report_is_pending(self):
        row = session_roster(['a@example.invalid'], [], complete=False)[0]
        self.assertIsNone(row['attendance'])
        self.assertEqual(row['rawStatus'], 'pending')
        self.assertEqual(row['effectiveStatus'], 'pending')

    def test_unidentified_attendee_requires_review(self):
        rows = session_roster(['a@example.invalid'], [{'id': 'guest', 'total_attendance_seconds': 300}], complete=True)
        self.assertEqual([r['status'] for r in rows], ['review', 'review'])

    def test_repeated_unverified_name_is_grouped_with_all_source_rows(self):
        rows = session_roster(set(), [
            {'id': 'ROW-1', 'display_name': 'Shaz Yousaf', 'intervals': [visit('00:00', '01:00')]},
            {'id': 'ROW-2', 'display_name': 'Shaz Yousaf (Unverified)', 'intervals': [visit('01:00', '02:00')]},
        ], complete=True)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['seconds'], 120)
        self.assertEqual(rows[0]['sourceRecordIds'], ['ROW-1', 'ROW-2'])
        self.assertEqual(rows[0]['status'], 'review')

    def test_direct_graph_identity_name_is_recovered_from_saved_raw_evidence(self):
        record = {
            'id': 'ROW-1', 'display_name': '',
            'raw_data': {'identity': {'displayName': 'Example Learner', 'id': 'GRAPH-ID'}},
            'total_attendance_seconds': 600,
        }
        self.assertEqual(attendance_display_name(record), 'Example Learner')
        self.assertEqual(session_roster(set(), [record], complete=True)[0]['name'], 'Example Learner')

    def test_email_normalization_and_reconnects(self):
        rows = session_roster([' A@EXAMPLE.invalid '], [{'email': 'a@example.invalid', 'intervals': [visit('00:00', '02:00')]},
            {'email': 'A@EXAMPLE.invalid', 'intervals': [visit('03:00', '05:00')]}], complete=True)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['attendance'], 1)

    def test_export_escapes_formulas_and_keeps_pending_blank(self):
        rows = session_roster(['=cmd@example.invalid'], [], complete=False)
        csv = attendance_csv(rows)
        self.assertTrue(csv.startswith('\ufeff'))
        self.assertIn("'=cmd", csv)
        self.assertIn('Raw attendance,Raw status,Effective attendance,Final outcome', csv)
        self.assertIn(',pending,,pending,0,', csv)

    def test_archive_paths_scope_module_group_occurrence(self):
        series = {'id': 'S', 'module_title': '../Calculus', 'module_catalogue_id': 'M'}
        path = archive_prefix(series, {'id': 'O1', 'session_number': 1}, {'group_id': 'G1'})
        self.assertEqual(len(path.split('/')), 3)
        self.assertNotIn('..', path)
        self.assertNotEqual(path, archive_prefix(series, {'id': 'O2', 'session_number': 1}, {'group_id': 'G1'}))
        self.assertNotEqual(path, archive_prefix(series, {'id': 'O1', 'session_number': 1}, {'group_id': 'G2'}))


class RawAttendancePersistenceTests(unittest.TestCase):
    def test_reporting_upsert_does_not_make_recovery_a_raw_presence(self):
        source = (ROOT.parent / 'learner_api' / 'teams_attendance.py').read_text(encoding='utf-8-sig')
        self.assertIn('attendance_status = EXCLUDED.attendance_status', source)
        self.assertIn('catchup_completed = EXCLUDED.catchup_completed', source)
        self.assertNotIn("attendance_status = CASE WHEN learner_attendance_details.catchup_completed THEN 'present'", source)

    def test_catchup_refresh_never_updates_the_original_attendance_status(self):
        source = (ROOT.parent / 'learner_api' / 'session_recovery.py').read_text(encoding='utf-8-sig')
        self.assertNotIn("SET attendance_status='present'", source)

    def test_transcript_preserves_speakers(self):
        self.assertEqual(transcript_text('WEBVTT\n\n1\n00:01 --> 00:03\n<v Speaker>Hello</v>'), 'Speaker: Hello')


class PaginationTests(unittest.TestCase):
    def test_follows_all_pages(self):
        get = Mock(side_effect=[{'value': [1], '@odata.nextLink': 'https://graph.microsoft.com/v1.0/users/a?page=2'}, {'value': [2]}])
        self.assertEqual(collection(get, 'users/a', 'https://graph.microsoft.com/v1.0'), [1, 2])
        self.assertEqual(get.call_args.args, ('GET', 'users/a?page=2'))

    def test_expanded_roster_continuation(self):
        get = Mock(return_value={'value': [2]})
        first = {'attendanceRecords': [1], 'attendanceRecords@odata.nextLink': 'https://graph.microsoft.com/v1.0/users/a/records?page=2'}
        self.assertEqual(collection(get, 'users/a/report', 'https://graph.microsoft.com/v1.0', first=first, key='attendanceRecords'), [1, 2])

    def test_rejects_cross_origin_without_sending_token(self):
        get = Mock(return_value={'value': [1], '@odata.nextLink': 'https://evil.invalid/v1.0/users/a'})
        with self.assertRaises(RuntimeError):
            collection(get, 'users/a', 'https://graph.microsoft.com/v1.0')
        self.assertEqual(get.call_count, 1)

    def test_cycle_is_failure_not_partial_success(self):
        with self.assertRaises(RuntimeError):
            collection(Mock(return_value={'value': [], '@odata.nextLink': 'users/a'}), 'users/a', 'https://graph.microsoft.com/v1.0')

    def test_second_page_error_propagates(self):
        get = Mock(side_effect=[{'value': [1], '@odata.nextLink': 'users/a?p=2'}, RuntimeError('429')])
        with self.assertRaises(RuntimeError):
            collection(get, 'users/a', 'https://graph.microsoft.com/v1.0')


class StorageUrlTests(unittest.TestCase):
    def test_recording_lifetime_does_not_change_existing_document_default(self):
        sign = Mock(return_value='synthetic-signature')
        ns = {'datetime': datetime, 'timezone': timezone, 'timedelta': timedelta,
            'settings': types.SimpleNamespace(AZURE_STORAGE_ACCOUNT='synthetic', AZURE_STORAGE_KEY='test-only', AZURE_SAS_TTL_MINUTES=15),
            'generate_blob_sas': sign, 'BlobSasPermissions': lambda **values: values,
            # Azure mode; the S3 branch is covered by learner_api.test_s3_storage_no_db.
            'blob_storage': types.SimpleNamespace(s3_enabled=lambda: False),
            'blob_url': lambda container, name: f'https://storage.invalid/{container}/{name}'}
        functions(ROOT.parent / 'learner_api/evidence_storage.py', {'get_read_sas'}, ns)
        before = datetime.now(timezone.utc)
        ns['get_read_sas']('documents', 'file.pdf')
        self.assertAlmostEqual((sign.call_args.kwargs['expiry'] - before).total_seconds(), 900, delta=2)
        ns['get_read_sas']('session-recordings', 'recording.mp4', ttl_minutes=240)
        self.assertAlmostEqual((sign.call_args.kwargs['expiry'] - before).total_seconds(), 14400, delta=2)
        self.assertEqual(sign.call_args.kwargs['permission'], {'read': True})
        self.assertEqual(sign.call_args.kwargs['blob_name'], 'recording.mp4')
        ns['get_read_sas']('session-recordings', 'recording.mp4', content_type='video/mp4', content_disposition='inline')
        self.assertEqual(sign.call_args.kwargs['content_type'], 'video/mp4')
        self.assertEqual(sign.call_args.kwargs['content_disposition'], 'inline')


class RegisterTests(unittest.TestCase):
    class Query(list):
        def using(self, *_args): return self
        def filter(self, *_args, **kwargs):
            if kwargs.get('email_normalized__in') is not None:
                allowed = set(kwargs['email_normalized__in'])
                return type(self)(row for row in self if row.email.strip().casefold() in allowed)
            if kwargs.get('actual_end__isnull') is False:
                return type(self)(row for row in self if row.actual_end is not None)
            if kwargs.get('pk__in') is not None:
                allowed = set(kwargs['pk__in'])
                return type(self)(row for row in self if row.id in allowed)
            return self
        def exclude(self, *_args, **kwargs): return self
        def only(self, *_args): return self
        def annotate(self, **_kwargs): return self
        def order_by(self, *_args): return self
        def values(self, *fields):
            # ORM subqueries now project module/series keys before roster reads.
            return [dict(zip(fields, row)) for row in self.values_list(*fields)]
        def values_list(self, *fields, **kwargs):
            def value(row, field):
                for part in field.split('__'):
                    row = getattr(row, part)
                return row
            return [value(row, fields[0]) if kwargs.get('flat') else tuple(value(row, field) for field in fields) for row in self]

    class Q:
        def __init__(self, **kwargs): pass
        def __or__(self, other): return self

    def roster(self, records, *, assigned=True, invited=True, launched=False, complete=True, stored_attendees=None, recovery_guest=False,
               display_name='Example Learner', role='attendee', protected=(), identity_rules=()):
        learner = types.SimpleNamespace(id=13, enrolment_id=7, full_name='Example Learner', email='a@example.invalid', coach_name='Coach')
        session = types.SimpleNamespace(id='S', module_catalogue_id='M', module_title='Module', attendees=['a@example.invalid'] if invited else [], presenters=list(protected))
        if stored_attendees is not None:
            session.attendees = stored_attendees
        start, end = instant('2026-09-16T09:00Z'), instant('2026-09-16T10:00Z')
        occurrences = [types.SimpleNamespace(id=f'O{i}', live_session_id='S', session_number=i, attendance_report_id=f'R{i}',
            actual_start=start, actual_end=end if complete else None, scheduled_start=start, scheduled_end=end,
            artifacts_synced_at=end, updated_at=end) for i in (1, 2)]
        launches = types.ModuleType('curriculum_api.session_results')
        launches.launch_expectations = lambda *_args: (defaultdict(set, {'S': {'a@example.invalid'}} if launched else {}),
            defaultdict(set, {'O1': {'a@example.invalid'}} if launched else {}))
        recovery = types.ModuleType('learner_api.session_recovery'); recovery.apply_recovery_to_rows = lambda rows: rows
        alternatives = types.ModuleType('learner_api.alternative_recovery')
        alternatives.approved_alternative_guests = lambda *_args: defaultdict(
            set, {'O1': {'a@example.invalid'}} if recovery_guest else {},
        )
        ns = {'__name__': 'learner_api.teams_attendance', '__package__': 'learner_api',
            'defaultdict': defaultdict, 'evidence_seconds': evidence_seconds, 'datetime': datetime,
            'projection_call': lambda name, function, *args, **kwargs: function(*args, **kwargs),
            'projection_operation': lambda name: nullcontext(),
            'datetime_timezone': timezone, 'parse_datetime': instant, 'Q': self.Q,
            'RawSQL': lambda sql, params: (sql, params),
            '_attendance_alias_rows': lambda *_args: [],
            'identity_rules': lambda *_args: list(identity_rules), 'apply_reviewed_identities': apply_reviewed_identities,
            'series_identity_emails': series_identity_emails,
            '_attendance_identity_link_rows': lambda *_args: [], 'attendance_name_key': attendance_name_key,
            '_replaced_attendance_sources': lambda *_args: {},
            'attendance_display_name': attendance_display_name,
            'timezone': types.SimpleNamespace(is_aware=lambda value: value.tzinfo is not None, is_naive=lambda value: value.tzinfo is None,
                localtime=lambda value: value, now=lambda: end), 'router': types.SimpleNamespace(db_for_read=lambda model: 'default'),
            'LearnerProfile': types.SimpleNamespace(objects=self.Query([learner])),
            'LearnerTrainingPlanModule': types.SimpleNamespace(objects=self.Query([
                types.SimpleNamespace(curriculum_module_id='M', learner=learner),
            ] if assigned else [])),
             'LiveSession': types.SimpleNamespace(objects=self.Query([session])),
             'LiveSessionOccurrence': types.SimpleNamespace(objects=self.Query(occurrences)),
             'LiveSessionAttendanceAlias': types.SimpleNamespace(objects=self.Query([])),
             'LiveSessionAttendance': types.SimpleNamespace(objects=self.Query([types.SimpleNamespace(id=f'ROW-{i}', occurrence_id='O1', graph_record_id=str(i),
                display_name=display_name, email=email, role=role, raw_data={}, intervals=intervals, total_attendance_seconds=0) for i, (email, intervals) in enumerate(records)])),
            'ModuleAuthoringModule': types.SimpleNamespace(objects=self.Query([types.SimpleNamespace(module_catalogue_id='M', group_id='G', _group_display_name='Group')]))}
        functions(ROOT.parent / 'learner_api/teams_attendance.py', {'_email', '_canonical_attendance_email', '_assigned_learner_emails_by_module',
            '_module_expected_emails', '_unique_exact_name_email', '_local_datetime', '_graph_datetime', '_attendance_interval_bounds',
            'fetch_verified_teams_attendance_rows'}, ns)
        # The shared invitation parser is also used by the incoming Teams code.
        # Load its real rules through AST so its lazy import cannot load Django.
        views = types.ModuleType('curriculum_api.views')
        views.__dict__.update(json=json, re=re)
        functions(ROOT / 'views.py', {'teams_series_email_list', 'parse_json_value', 'clean_str'}, views.__dict__)
        with patch.dict(sys.modules, {'curriculum_api.views': views, 'curriculum_api.session_results': launches,
                'learner_api.session_recovery': recovery, 'learner_api.alternative_recovery': alternatives}), patch('socket.socket', side_effect=AssertionError('Network forbidden')):
            return ns['fetch_verified_teams_attendance_rows'](learner_emails=['a@example.invalid'])

    def test_register_unions_devices_and_preserves_source_identity(self):
        rows = self.roster([('a@example.invalid', [visit('00:00', '02:00')]), ('a@example.invalid', [visit('01:00', '03:01')])])
        self.assertEqual(rows[0]['attended_seconds'], 181)
        self.assertEqual(rows[0]['attendance_status'], 'present')
        self.assertEqual((rows[0]['learner_profile_id'], rows[0]['enrolment_id']), (13, 7))
        self.assertEqual(rows[1]['attendance_status'], 'absent')

    def test_different_email_presenter_uses_same_unique_part_policy_in_reporting(self):
        rows = self.roster([('other@another.invalid', [visit('00:00', '03:01')])],
                           display_name='Learner', role='Presenter')
        self.assertEqual([row['attendance_status'] for row in rows], ['present', 'absent'])
        self.assertEqual(rows[0]['attended_seconds'], 181)

    def test_explicit_meeting_presenter_is_not_guessed_onto_learner(self):
        rows = self.roster([('staff@another.invalid', [visit('00:00', '03:01')])],
                           display_name='Learner', role='Presenter', protected=['staff@another.invalid'])
        self.assertEqual([row['attendance_status'] for row in rows], ['absent', 'absent'])

    def test_reporting_resolves_stale_reviewed_email_to_the_same_profile(self):
        for source_email in ('a@example.invalid', 'personal@example.invalid'):
            with self.subTest(source_email=source_email):
                rows = self.roster([(source_email, [visit('00:00', '03:01')])], identity_rules=[{
                    'module_catalogue_id': 'M', 'identity_kind': 'email',
                    'identity_value': source_email, 'learner_profile_id': 13,
                    'canonical_email': 'old@example.invalid', 'active': True, 'revision': 1,
                }])
                self.assertEqual([row['attendance_status'] for row in rows], ['present', 'absent'])
                self.assertEqual([row['attended_seconds'] for row in rows], [181, 0])
                self.assertEqual(rows[0]['learner_profile_id'], 13)
                self.assertEqual(rows[0]['learner_email'], 'a@example.invalid')

    def test_stored_json_invitees_keep_verified_attendance_and_ignore_invalid_entries(self):
        rows = self.roster([('a@example.invalid', [visit('00:00', '03:01')])],
            stored_attendees='[" A@EXAMPLE.INVALID ", "a@example.invalid", "invalid", "a"]')
        self.assertEqual(len(rows), 2)
        self.assertEqual([row['attendance_status'] for row in rows], ['present', 'absent'])
        self.assertEqual([row['occurrence_id'] for row in rows], ['O1', 'O2'])

    def test_join_does_not_add_an_unassigned_person_to_the_roster(self):
        self.assertEqual(self.roster([], assigned=False, invited=False, launched=True), [])

    def test_approved_recovery_guest_is_expected_only_for_target_occurrence(self):
        rows = self.roster([], assigned=False, invited=False, recovery_guest=True)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['occurrence_id'], 'O1')
        self.assertEqual(rows[0]['attendance_status'], 'absent')
        self.assertEqual(rows[0]['eligibility_reason'], 'approved_recovery_guest')

    def test_pending_report_never_publishes_absence(self):
        self.assertEqual(self.roster([], complete=False), [])

    def test_unique_exact_unverified_name_matches_the_module_learner(self):
        rows = self.roster([('', [visit('00:00', '03:01')])])
        self.assertEqual([row['occurrence_id'] for row in rows], ['O1', 'O2'])
        self.assertEqual([row['attendance_status'] for row in rows], ['present', 'absent'])

    def test_short_name_matches_in_reporting_without_changing_another_occurrence(self):
        for name in ['Example (Unverified)', 'Learner', 'Example L', 'Examlpe Learner']:
            with self.subTest(name=name):
                rows = self.roster([('', [visit('00:00', '03:01')])], display_name=name)
                self.assertEqual([row['occurrence_id'] for row in rows], ['O1', 'O2'])
                self.assertEqual([row['attendance_status'] for row in rows], ['present', 'absent'])
                self.assertEqual([row['attended_seconds'] for row in rows], [181, 0])


class SharedSessionRosterQueryTests(unittest.TestCase):
    def test_shared_module_without_occurrences_uses_its_plan_roster(self):
        read = Mock(side_effect=[[], [{
            'id': 'SOURCE-O', 'attendance_report_id': 'R', 'actual_end': '2026-10-01',
        }], []])
        effective = Mock(return_value=[{'source_occurrence_id': 'SOURCE-O', 'learner_profile_id': 33,
                                       'learner_email': 'destination@example.invalid'}])
        namespace = {'read': read, 'effective_module_register_rows': effective}
        functions(ROOT / 'session_results.py', {'replaced_module_register_rows'}, namespace)
        replaced = types.ModuleType('learner_api.replaced_teams_attendance')
        replaced.REPLACED_ATTENDANCE_LATERAL_SQL = 'LEFT JOIN LATERAL (SELECT NULL) replaced_attendance ON true'

        with patch.dict(sys.modules, {'learner_api.replaced_teams_attendance': replaced}):
            rows = namespace['replaced_module_register_rows']('DEST', ['SOURCE-O'])

        self.assertEqual(rows[1]['learner_profile_id'], 33)
        query, params = read.call_args_list[1].args
        self.assertIn('teams_shared_source_module_id', query)
        self.assertIn('WITH RECURSIVE shared', query)
        self.assertNotIn('learner_training_plan_modules', query)
        self.assertEqual(params, ['DEST', ['SOURCE-O']])
        effective.assert_called_once_with('DEST', [{'id': 'SOURCE-O', 'attendance_report_id': 'R', 'actual_end': '2026-10-01'}])
        saved_query, saved_params = read.call_args_list[2].args
        self.assertIn('module_catalogue_id=%s', saved_query)
        self.assertEqual(saved_params, ['DEST', ['SOURCE-O']])


class KnownLearnerEmailTests(unittest.TestCase):
    def setUp(self):
        self.read = Mock(return_value=[{'email': 'learner@example.invalid'}])
        self.ns = {'read': self.read}
        functions(ROOT / 'session_results.py', {'known_learner_emails'}, self.ns)

    def test_lookup_is_bounded_to_normalized_reported_addresses(self):
        result = self.ns['known_learner_emails']([' LEARNER@example.invalid ', 'learner@example.invalid', '', None])
        self.assertEqual(result, {'learner@example.invalid'})
        sql, params = self.read.call_args.args
        self.assertIn('"Learner".learners', sql)
        self.assertNotIn('Created_users', sql)
        self.assertEqual(params, [['learner@example.invalid']])

    def test_guests_without_email_do_not_trigger_directory_queries(self):
        self.assertEqual(self.ns['known_learner_emails'](['', None, ' ']), set())
        self.read.assert_not_called()


class EndpointTests(unittest.TestCase):
    def setUp(self):
        self.network = patch('socket.socket', side_effect=AssertionError('Network forbidden'))
        self.network.start(); self.addCleanup(self.network.stop)
        learner_package = types.ModuleType('learner_api')
        learner_package.__path__ = [str(ROOT.parent / 'learner_api')]
        alternatives = types.ModuleType('learner_api.alternative_recovery')
        alternatives.alternative_occurrence_id = lambda key: str(key or '').removeprefix('alternative:')
        learner_modules = patch.dict(sys.modules, {
            'learner_api': learner_package,
            'learner_api.alternative_recovery': alternatives,
        })
        learner_modules.start(); self.addCleanup(learner_modules.stop)
        self.ns = {'__name__': 'curriculum_api.session_results', '__package__': 'curriculum_api', 'functools': functools, 'json': json,
            'JsonResponse': Response, 'HttpResponse': Response, 'HttpResponseRedirect': lambda url: Response({'location': url}, 302),
            'DatabaseError': type('DatabaseError', (Exception,), {}), 'defaultdict': defaultdict,
            'log': logging.getLogger('test'), 'require_GET': lambda f: f, 'require_POST': lambda f: f,
            'csrf_protect': lambda f: f, '_auth_gate_enabled': lambda: True,
            'authenticate_request': lambda req: req.account, '_unauthenticated': lambda req: Response(status=401),
            '_forbidden': lambda roles: Response(status=403), '_read_only_learner_view': lambda: Response(status=403),
            '_target_learner_id': lambda req, kwargs, **opts: kwargs.get('learner_id'),
            'instant': instant, 'session_roster': session_roster, 'attendance_csv': attendance_csv,
            'session_runs': session_runs, 'evidence_seconds': evidence_seconds, 'attendance_name_key': attendance_name_key,
            'attendance_display_name': attendance_display_name,
            'apply_reviewed_identities': apply_reviewed_identities, 'identity_key': identity_key,
            'series_identity_emails': series_identity_emails,
            'record_key': record_key, 'link_specs': link_specs, 'unmatched_roster': unmatched_roster, 'attendance_bot': attendance_bot,
            'identity_rules': Mock(return_value=[]),
            'current_status_sql': current_status_sql,
            'effective_module_register_rows': Mock(return_value=[]),
            'known_learner_emails': Mock(return_value=set()),
            'hidden_artifact_ids': hidden_artifact_ids, 'recording_transcript_links': recording_transcript_links,
            'transcript_timing_ready': transcript_timing_ready, 'artifact_metadata': artifact_metadata,
            'active_artifacts': active_artifacts,
            'timezone': types.SimpleNamespace(now=lambda: datetime(2026, 9, 16, 12, tzinfo=timezone.utc))}
        functions(ROOT.parent / 'login/permissions.py', {'require_role', '_learner_progress_gate', 'learner_self_or_staff'}, self.ns)
        functions(ROOT / 'session_results.py', {'json_value', 'merge_session_register_rows', 'replaced_module_register_rows', 'result_rows', 'admin_session', 'learner_results', 'learner_content',
            'module_results', 'stored_content', 'queue_sync', 'learner_join', 'apply_recovery', 'unavailable', 'archive_schema_missing',
            'attendance_alias_rows', 'attendance_identity_link_rows', 'learner_series', 'join_url_for', 'learner_join_failure',
            'recording_visibility', 'export_attendance', 'link_attendance_alias'}, self.ns)
        functions(ROOT / 'attendance' / 'infrastructure' / 'attendance_link_store.py', {'save_rule'}, self.ns)
        self.real_attendance_identity_link_rows = self.ns['attendance_identity_link_rows']
        self.ns['attendance_identity_link_rows'] = Mock(return_value=[])
        self.ns['replaced_module_register_rows'] = Mock(return_value=[])
        self.cursor = Mock(); self.cursor.__enter__ = Mock(return_value=self.cursor); self.cursor.__exit__ = Mock(return_value=False)
        self.ns['connections'] = {'default': types.SimpleNamespace(cursor=lambda: self.cursor)}
        self.ns['read'] = Mock(return_value=[])
        self.ns['launch_expectations'] = lambda *args: (defaultdict(set), defaultdict(set))
        self.ns['start_requested_sync'] = Mock(return_value=True)
        self.ns['add_sync_progress'] = Mock()
        self.ns['linked_session_items'] = Mock(return_value={})
        callbacks = []

        @contextmanager
        def atomic(**_kwargs):
            try:
                yield
            except Exception:
                callbacks.clear()
                raise
            pending = list(callbacks)
            callbacks.clear()
            for callback in pending:
                callback()
        self.ns['transaction'] = types.SimpleNamespace(atomic=atomic, on_commit=callbacks.append)

    def req(self, role='admin', subject_id=7, method='GET'):
        return types.SimpleNamespace(account=types.SimpleNamespace(role=role, subject_id=subject_id) if role else None, GET={}, method=method)

    def test_admin_endpoint_rejects_learner_without_read(self):
        response = self.ns['admin_session'](self.req('learner'), series_id='S', session_number=1)
        self.assertEqual(response.status_code, 403); self.ns['read'].assert_not_called()

    def test_unauthenticated_rejected(self):
        self.assertEqual(self.ns['admin_session'](self.req(None), series_id='S', session_number=1).status_code, 401)

    def test_other_learner_cannot_read_or_download(self):
        for endpoint, params in [('learner_results', {'session_number': 1}), ('learner_content', {'artifact_id': 'A'})]:
            response = self.ns[endpoint](self.req('learner'), kind='commercial', learner_id=8, series_id='S', **params)
            self.assertEqual(response.status_code, 404)
        self.ns['read'].assert_not_called()

    def test_visibility_requires_staff_and_boolean_and_scopes_the_recording(self):
        for role in (None, 'learner', 'employer'):
            response = self.ns['recording_visibility'](self.req(role, method='POST'), series_id='S', artifact_id='A')
            self.assertIn(response.status_code, (401, 403))
        self.cursor.execute.assert_not_called()
        req = self.req('staff', method='POST'); req.body = b'{"hidden":"false"}'
        self.assertEqual(self.ns['recording_visibility'](req, 'S', 'A').status_code, 400)
        req.body = b'{"hidden":true}'
        self.cursor.fetchone.return_value = None
        self.assertEqual(self.ns['recording_visibility'](req, 'OTHER', 'A').status_code, 404)
        self.cursor.fetchone.return_value = ('A',)
        self.assertEqual(self.ns['recording_visibility'](req, 'S', 'A')['hiddenFromLearners'], True)
        sql, params = self.cursor.execute.call_args.args
        self.assertEqual(params, ['true', 'A', 'S'])
        self.assertIn("o.live_session_id=%s", sql)
        self.assertIn("a.artifact_type='recording'", sql)

    def test_attendance_alias_link_is_staff_only_and_recalculates_saved_module(self):
        for role in (None, 'learner', 'employer'):
            req = self.req(role, method='POST'); req.body = b'{}'
            self.assertIn(self.ns['link_attendance_alias'](req, 'S', 1).status_code, (401, 403))
        self.ns['read'].assert_not_called()

        req = self.req('staff', method='POST')
        req.body = b'{"aliasEmail":"Other@Example.invalid","learnerProfileId":7}'
        self.ns['read'].side_effect = [
            [{'id': 'O', 'module_catalogue_id': 'M'}],
            [{'learner_profile_id': 7, 'learner_email': 'learner@example.invalid', 'learner_name': 'Learner A'}],
            [{'id': 'ROW-1', 'occurrence_id': 'O', 'email': 'other@example.invalid'}],
            [],
        ]
        attendance = types.ModuleType('learner_api.teams_attendance')
        attendance.sync_verified_teams_attendance_reporting = Mock(return_value=1)
        with patch.dict(sys.modules, {'learner_api.teams_attendance': attendance}):
            response = self.ns['link_attendance_alias'](req, 'S', 1)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['aliasEmail'], 'other@example.invalid')
        sql, params = next(call.args for call in self.cursor.execute.call_args_list if 'INSERT INTO curriculum.live_session_attendance_identity_rules' in call.args[0])
        self.assertEqual(params[:5], ['M', 'email', 'other@example.invalid', 7, 'learner@example.invalid'])
        attendance.sync_verified_teams_attendance_reporting.assert_called_once_with(module_refs=['M'])

    def test_email_less_identity_link_is_module_scoped_and_recalculates_saved_module(self):
        req = self.req('staff', method='POST')
        req.body = b'{"aliasEmail":"","sourceRecordIds":["ROW-1","ROW-2"],"learnerProfileId":7}'
        self.ns['read'].side_effect = [
            [{'id': 'O', 'module_catalogue_id': 'M'}],
            [{'learner_profile_id': 7, 'learner_email': 'learner@example.invalid', 'learner_name': 'Shezreah Yousaf'}],
            [{'id': key, 'occurrence_id': 'O', 'display_name': 'Shaz Yousaf', 'raw_data': {'identity': {'id': 'same-guest'}}} for key in ['ROW-1', 'ROW-2']],
            [],
        ]
        attendance = types.ModuleType('learner_api.teams_attendance')
        attendance.sync_verified_teams_attendance_reporting = Mock(return_value=1)
        with patch.dict(sys.modules, {'learner_api.teams_attendance': attendance}):
            response = self.ns['link_attendance_alias'](req, 'S', 1)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['sourceRecordIds'], ['ROW-1', 'ROW-2'])
        insert_calls = [call.args for call in self.cursor.execute.call_args_list if 'INSERT INTO curriculum.live_session_attendance_identity_rules' in call.args[0]]
        self.assertEqual(len(insert_calls), 1)
        self.assertEqual(insert_calls[0][1][:3], ['M', 'guest_name', 'shaz yousaf'])
        self.assertEqual(response['scope'], 'module')
        attendance.sync_verified_teams_attendance_reporting.assert_called_once_with(module_refs=['M'])

    def test_missing_optional_alias_table_does_not_hide_saved_results(self):
        cause = Exception('Undefined table')
        cause.sqlstate = '42P01'
        error = self.ns['DatabaseError']('Alias table is not installed')
        error.__cause__ = cause
        self.ns['read'].side_effect = error

        self.assertEqual(self.ns['attendance_alias_rows']('M'), [])

        self.ns['attendance_identity_link_rows'] = self.real_attendance_identity_link_rows
        self.ns['read'].side_effect = error
        self.assertEqual(self.ns['attendance_identity_link_rows'](['O']), [])

    def test_pdf_export_is_staff_only_and_uses_saved_session_evidence(self):
        for role in (None, 'learner', 'employer'):
            response = self.ns['export_attendance'](self.req(role), series_id='S', session_number=1, file_format='pdf')
            self.assertIn(response.status_code, (401, 403))
        self.ns['read'].assert_not_called()
        self.ns['read'].return_value = [{'id': 'S'}]
        saved = {'id': 'O', 'attendance': []}
        self.ns['result_rows'] = Mock(return_value=[saved])
        pdf = types.ModuleType('curriculum_api.attendance.domain.session_attendance_pdf')
        pdf.build_attendance_pdf = Mock(return_value=b'%PDF-synthetic')
        with patch.dict(sys.modules, {'curriculum_api.attendance.domain.session_attendance_pdf': pdf}):
            response = self.ns['export_attendance'](self.req('staff'), series_id='S', session_number=1, file_format='pdf')
        pdf.build_attendance_pdf.assert_called_once_with(saved)
        self.assertEqual(response.content, b'%PDF-synthetic')
        self.assertEqual(response['Cache-Control'], 'private, no-store')
        self.assertIn('.pdf', response['Content-Disposition'])
        self.cursor.execute.assert_not_called()

    def test_hidden_recording_and_transcript_downloads_are_denied_before_signing(self):
        self.ns['learner_series'] = Mock(return_value=(object(), {'id': 'S'}))
        self.ns['read'].return_value = [
            {'id': 'V', 'artifact_type': 'recording', 'content_correlation_id': 'pair', 'metadata': {'lmsHiddenFromLearners': True}},
            {'id': 'T', 'artifact_type': 'transcript', 'content_correlation_id': 'pair'},
        ]
        for kind in ('commercial', 'apprenticeship'):
            for artifact in ('V', 'T', 'OTHER'):
                response = self.ns['learner_content'](self.req('learner'), kind=kind, learner_id=7, series_id='S', artifact_id=artifact)
                self.assertEqual(response.status_code, 404)

    def test_hidden_media_is_removed_from_learner_result_payload(self):
        self.ns['attendance_alias_rows'] = Mock(return_value=[])
        self.ns['apply_recovery'] = lambda rows: None
        self.ns['read'].side_effect = [[{'id': 'O', 'session_number': 1, 'status': 'completed',
            'scheduled_start': '2026-09-16T09:00Z', 'scheduled_end': '2026-09-16T10:00Z'}], [], [], [
            {'id': 'V', 'occurrence_id': 'O', 'artifact_type': 'recording', 'metadata': {'lmsHiddenFromLearners': True}},
            {'id': 'T', 'occurrence_id': 'O', 'artifact_type': 'transcript', 'transcript_text': 'Private speech'},
        ]]
        rows = self.ns['result_rows']({'id': 'S'}, session_number=1, email='a@example.invalid')
        self.assertEqual(rows[0]['artifacts'], [])
        self.assertNotIn('Private speech', json.dumps(rows, default=str))

    def test_employer_cannot_access_private_results(self):
        self.assertEqual(self.ns['learner_results'](self.req('employer'), kind='apprenticeship', learner_id=7, series_id='S', session_number=1).status_code, 403)

    def test_unassigned_module_rejected(self):
        self.ns['learner_series'] = Mock(return_value=(None, None))
        self.assertEqual(self.ns['learner_results'](self.req('learner'), kind='apprenticeship', learner_id=7, series_id='S', session_number=1).status_code, 404)

    def test_learner_results_filter_own_email(self):
        self.ns['learner_series'] = Mock(return_value=(types.SimpleNamespace(email=' A@EXAMPLE.invalid '), {'id': 'S'}))
        self.ns['result_rows'] = Mock(return_value=[])
        for kind in ('commercial', 'apprenticeship'):
            self.assertEqual(self.ns['learner_results'](self.req('learner'), kind=kind, learner_id=7, series_id='S', session_number=2).status_code, 200)
        self.ns['result_rows'].assert_called_with({'id': 'S'}, session_number=2, email='a@example.invalid')

    def test_result_rows_never_returns_other_students_or_graph_urls(self):
        self.ns['attendance_alias_rows'] = Mock(return_value=[])
        self.ns['apply_recovery'] = lambda rows: None
        self.ns['read'].side_effect = [[{'id': 'O', 'session_number': 1, 'status': 'completed', 'attendance_report_id': 'R',
            'actual_end': '2026-09-16T10:00Z', 'scheduled_start': '2026-09-16T09:00Z', 'scheduled_end': '2026-09-16T10:00Z'}],
            [{'id': 'A', 'occurrence_id': 'O', 'email': 'a@example.invalid', 'total_attendance_seconds': 200, 'raw_data': {'private': True}}],
            [{'occurrence_id': 'O', 'learner_profile_id': 7, 'learner_email': 'a@example.invalid',
              'learner_name': 'Learner A', 'attendance_status': 'present', 'attended_seconds': 200}], []]
        rows = self.ns['result_rows']({'id': 'S', 'attendees': ['a@example.invalid', 'b@example.invalid']}, session_number=1, email='a@example.invalid')
        self.assertEqual(len(rows[0]['attendance']), 1)
        self.assertNotIn('raw_data', json.dumps(rows, default=str))
        self.assertEqual(self.ns['read'].call_args_list[0].args[1], ['S', 1])

    def test_retained_wrong_week_transcript_is_not_in_current_staff_or_learner_results(self):
        occurrence = {'id': 'O', 'session_number': 1, 'status': 'completed', 'attendance_report_id': 'R',
            'actual_end': '2026-09-16T10:00Z', 'scheduled_start': '2026-09-16T09:00Z', 'scheduled_end': '2026-09-16T10:00Z'}
        artifact = {'id': 'CURRENT', 'occurrence_id': 'O', 'artifact_type': 'transcript',
            'created_datetime': '2026-09-16T09:00Z', 'end_datetime': '2026-09-16T10:00Z',
            'archive_status': 'ready', 'transcript_text': 'Synthetic current transcript', 'metadata': {}}
        retired = {**artifact, 'id': 'OLD-COPY', 'transcript_text': 'Synthetic other-week transcript',
            'metadata': {'lmsRetainedDuplicate': {'version': 1, 'targetOccurrenceId': 'OTHER-WEEK'}}}
        self.ns['attendance_alias_rows'] = Mock(return_value=[])
        self.ns['apply_recovery'] = lambda rows: None
        for email in (None, 'learner@example.invalid'):
            self.ns['read'].side_effect = [[occurrence], [], [], [retired, artifact]]
            rows = self.ns['result_rows']({'id': 'S', 'attendees': []}, session_number=1, email=email)
            self.assertEqual([row['id'] for row in rows[0]['artifacts']], ['CURRENT'])
            self.assertNotIn('other-week transcript', json.dumps(rows, default=str))

    def test_staff_register_contains_only_module_learners(self):
        self.ns['apply_recovery'] = lambda rows: None
        self.ns['read'].side_effect = [[{
            'id': 'O', 'session_number': 1, 'status': 'completed',
            'attendance_report_id': 'R', 'actual_end': '2026-09-16T10:00Z',
            'scheduled_start': '2026-09-16T09:00Z', 'scheduled_end': '2026-09-16T10:00Z',
        }], [{
            'id': 'LEARNER', 'occurrence_id': 'O', 'email': 'learner@example.invalid',
            'display_name': 'Learner', 'total_attendance_seconds': 240,
         }, {
             'id': 'TUTOR', 'occurrence_id': 'O', 'email': 'tutor@example.invalid',
             'display_name': 'Tutor', 'role': 'Presenter', 'total_attendance_seconds': 3600,
        }], [{
            'occurrence_id': 'O', 'learner_profile_id': 7,
            'learner_email': 'learner@example.invalid', 'learner_name': 'Module Learner',
            'attendance_status': 'absent', 'attended_seconds': 0,
         }], [], []]

        rows = self.ns['result_rows']({'id': 'S', 'presenters': ['tutor@example.invalid']}, session_number=1)

        self.assertEqual([person['email'] for person in rows[0]['attendance']], ['learner@example.invalid'])
        self.assertEqual(rows[0]['attendance'][0]['name'], 'Module Learner')
        self.assertNotIn('tutor@example.invalid', json.dumps(rows, default=str))

    def test_direct_presence_wins_over_saved_absence_only_in_its_own_session(self):
        self.ns['apply_recovery'] = lambda rows: None
        occurrences = [{
            'id': key, 'session_number': number, 'status': 'completed',
            'attendance_report_id': 'REPORT-' + key, 'actual_end': '2026-09-16T10:00Z',
            'scheduled_start': '2026-09-16T09:00Z', 'scheduled_end': '2026-09-16T10:00Z',
        } for number, key in enumerate(('O1', 'O2'), 1)]
        register = [{
            'occurrence_id': key, 'learner_profile_id': learner_id,
            'learner_email': email, 'learner_name': name,
            'attendance_status': 'absent', 'attended_seconds': 0,
        } for key in ('O1', 'O2') for learner_id, email, name in (
            (7, 'a@example.invalid', 'Learner A'), (8, 'b@example.invalid', 'Learner B'))]
        records = [
            {'id': 'A1', 'occurrence_id': 'O1', 'email': ' A@EXAMPLE.INVALID ', 'total_attendance_seconds': 240},
            {'id': 'A2', 'occurrence_id': 'O1', 'email': 'a@example.invalid', 'total_attendance_seconds': 0},
            {'id': 'UNKNOWN', 'occurrence_id': 'O1', 'email': 'outsider@example.invalid', 'total_attendance_seconds': 600},
        ]
        self.ns['read'].side_effect = [occurrences, records, register, [], []]
        result = self.ns['result_rows']({'id': 'S', 'module_catalogue_id': 'M'})
        self.assertEqual([(row['email'], row['attendance']) for row in result[0]['attendance']],
                         [('a@example.invalid', 1), ('b@example.invalid', 0)])
        self.assertTrue(all(row['attendance'] == 0 for row in result[1]['attendance']))
        self.assertEqual([row['email'] for row in result[0]['unmatchedAttendance']], ['outsider@example.invalid'])

    def test_inherited_member_matches_report_without_a_saved_register_row(self):
        self.ns['apply_recovery'] = lambda rows: None
        occurrence = {'id': 'O', 'session_number': 1, 'status': 'completed',
                      'attendance_report_id': 'R', 'actual_end': '2026-10-07T12:00Z',
                      'scheduled_start': '2026-10-07T10:00Z', 'scheduled_end': '2026-10-07T12:00Z'}
        self.ns['effective_module_register_rows'].return_value = [{
            'occurrence_id': 'O', 'learner_profile_id': 7, 'learner_email': 'inherited@example.invalid',
            'learner_name': 'Inherited Learner', 'attendance_status': 'absent', 'attended_seconds': 0,
        }]
        self.ns['read'].side_effect = [[occurrence], [
            {'id': 'A', 'occurrence_id': 'O', 'email': 'inherited@example.invalid', 'total_attendance_seconds': 7600},
            {'id': 'B', 'occurrence_id': 'O', 'email': 'outsider@example.invalid', 'total_attendance_seconds': 7600},
        ], [], [], []]
        result = self.ns['result_rows']({'id': 'S', 'module_catalogue_id': 'M'})[0]
        self.assertEqual([(r['email'], r['attendance']) for r in result['attendance']], [('inherited@example.invalid', 1)])
        self.assertEqual([r['email'] for r in result['unmatchedAttendance']], ['outsider@example.invalid'])

    def test_unmatched_hides_known_outside_learners_regardless_of_duration(self):
        self.ns['apply_recovery'] = lambda rows: None
        self.ns['known_learner_emails'].return_value = {'outside@example.invalid', 'member@example.invalid'}
        occurrence = {'id': 'O', 'session_number': 1, 'status': 'completed',
                      'attendance_report_id': 'R', 'actual_end': '2026-10-07T12:00Z',
                      'scheduled_start': '2026-10-07T10:00Z', 'scheduled_end': '2026-10-07T12:00Z'}
        for seconds in (0, 60, 7200):
            with self.subTest(seconds=seconds):
                records = [
                    {'id': 'OUT', 'occurrence_id': 'O', 'email': ' OUTSIDE@example.invalid ', 'total_attendance_seconds': seconds},
                    {'id': 'IN', 'occurrence_id': 'O', 'email': 'member@example.invalid', 'total_attendance_seconds': 7200},
                    {'id': 'UNKNOWN', 'occurrence_id': 'O', 'email': 'unknown@example.invalid', 'total_attendance_seconds': 600},
                    {'id': 'GUEST', 'occurrence_id': 'O', 'email': '', 'display_name': 'Unknown Guest', 'total_attendance_seconds': 600},
                    {'id': 'BOT', 'occurrence_id': 'O', 'email': '', 'display_name': 'Example Notetaker', 'total_attendance_seconds': 7200},
                    {'id': 'BOT-EMAIL', 'occurrence_id': 'O', 'email': 'recorder@fireflies.ai', 'display_name': 'Recording assistant', 'total_attendance_seconds': 7200},
                ]
                register = [{'occurrence_id': 'O', 'learner_profile_id': 7, 'learner_email': 'member@example.invalid',
                             'learner_name': 'Module Member', 'attendance_status': 'absent', 'attended_seconds': 0}]
                self.ns['read'].side_effect = [[occurrence], records, register, [], []]
                result = self.ns['result_rows']({'id': 'S', 'module_catalogue_id': 'M'})[0]
                self.assertEqual({r['email'] for r in result['unmatchedAttendance']}, {'unknown@example.invalid', ''})
                self.assertEqual([(r['email'], r['attendance'], r['seconds']) for r in result['attendance']],
                                 [('member@example.invalid', 1, 7200)])
                self.assertEqual(records[0]['total_attendance_seconds'], seconds)
                self.assertEqual(len(records), 6)  # Hidden rows remain in the original evidence.

    def test_saved_identity_follows_profile_email_and_replaces_stale_absence(self):
        self.ns['apply_recovery'] = lambda rows: None
        self.ns['attendance_alias_rows'] = Mock(return_value=[])
        occurrence = {'id': 'O', 'session_number': 1, 'status': 'completed',
                      'attendance_report_id': 'R', 'actual_end': '2026-10-07T12:00Z',
                      'scheduled_start': '2026-10-07T10:00Z', 'scheduled_end': '2026-10-07T12:00Z'}
        source = {'id': 'A', 'occurrence_id': 'O', 'email': 'current@example.invalid',
                  'display_name': 'Example', 'total_attendance_seconds': 7090, 'intervals': []}
        rule = {'identity_kind': 'email', 'identity_value': source['email'],
                'learner_profile_id': 7, 'canonical_email': 'old@example.invalid',
                'display_name': 'Example', 'active': True, 'revision': 1}
        register = [{'occurrence_id': 'O', 'learner_profile_id': 7,
                     'learner_email': source['email'], 'learner_name': 'Example Learner',
                     'attendance_status': 'absent', 'attended_seconds': 0}]
        original = copy.deepcopy((source, rule, register))
        self.ns['identity_rules'].return_value = [rule]
        self.ns['known_learner_emails'].return_value = {source['email']}
        self.ns['read'].side_effect = [[occurrence], [source], register, []]
        result = self.ns['result_rows']({'id': 'S', 'module_catalogue_id': 'M'})[0]
        self.assertEqual(result['unmatchedAttendance'], [])
        self.assertEqual(result['attendance'][0]['email'], source['email'])
        self.assertEqual(result['attendance'][0]['seconds'], 7090)
        self.assertEqual(result['attendance'][0]['attendance'], 1)
        self.assertEqual(result['linkedIdentities'][0]['learnerName'], 'Example Learner')
        self.assertEqual(result['linkedIdentities'][0]['aliasEmail'], source['email'])
        self.assertEqual(result['linkedIdentities'][0]['revision'], 1)
        self.assertEqual((source, rule, register), original)
        self.cursor.execute.assert_not_called()

    def test_unmatched_saved_link_preserves_source_identity_and_corrected_link_restores_presence(self):
        self.ns['apply_recovery'] = lambda rows: None
        self.ns['attendance_alias_rows'] = Mock(return_value=[])
        occurrence = {'id': 'O', 'session_number': 1, 'status': 'completed',
                      'attendance_report_id': 'R', 'actual_end': '2026-10-07T12:00Z',
                      'scheduled_start': '2026-10-07T10:00Z', 'scheduled_end': '2026-10-07T12:00Z'}
        register = [{'occurrence_id': 'O', 'learner_profile_id': 8,
                     'learner_email': 'current@example.invalid', 'learner_name': 'Example Learner',
                     'attendance_status': 'absent', 'attended_seconds': 0}]
        for source_email in ('', 'personal@example.invalid'):
            with self.subTest(source_email=source_email):
                source = {'id': 'A', 'occurrence_id': 'O', 'email': source_email,
                          'display_name': 'Example Guest', 'total_attendance_seconds': 7090, 'intervals': []}
                original = copy.deepcopy(source)
                rule = {'module_catalogue_id': 'M', 'identity_kind': 'email' if source_email else 'guest_name',
                        'identity_value': source_email or 'example guest', 'learner_profile_id': 7,
                        'canonical_email': 'old@example.invalid', 'display_name': 'Example Guest',
                        'active': True, 'revision': 1}
                self.ns['identity_rules'].return_value = [rule]
                self.ns['read'].side_effect = [[occurrence], [source], register, []]
                result = self.ns['result_rows']({'id': 'S', 'module_catalogue_id': 'M'})[0]
                self.assertEqual(len(result['unmatchedAttendance']), 1)
                person = result['unmatchedAttendance'][0]
                self.assertEqual(person['email'], source_email)
                self.assertEqual(person['seconds'], 7090)
                self.assertEqual(person['sourceRecordIds'], ['A'])
                self.assertEqual(result['linkedIdentities'][0]['sourceRecordIds'], ['A'])
                self.assertEqual(result['attendance'][0]['seconds'], 0)
                self.assertEqual(source, original)
                self.ns['identity_rules'].return_value = [{**rule, 'learner_profile_id': 8,
                    'canonical_email': 'current@example.invalid', 'revision': 2}]
                self.ns['read'].side_effect = [[occurrence], [source], register, []]
                corrected = self.ns['result_rows']({'id': 'S', 'module_catalogue_id': 'M'})[0]
                self.assertEqual(corrected['unmatchedAttendance'], [])
                self.assertEqual(corrected['attendance'][0]['seconds'], 7090)
                self.assertEqual(corrected['attendance'][0]['attendance'], 1)
                self.assertEqual(source, original)

    def test_known_module_member_requiring_identity_review_stays_visible(self):
        self.ns['apply_recovery'] = lambda rows: None
        self.ns['known_learner_emails'].return_value = {'member@example.invalid'}
        self.ns['apply_reviewed_identities'] = lambda rows, *args, **kwargs: [
            {**row, 'identityReviewRequired': True} for row in rows]
        self.ns['read'].side_effect = [[{
            'id': 'O', 'session_number': 1, 'status': 'completed', 'attendance_report_id': 'R',
            'actual_end': '2026-10-07T12:00Z', 'scheduled_start': '2026-10-07T10:00Z', 'scheduled_end': '2026-10-07T12:00Z',
        }], [{'id': 'A', 'occurrence_id': 'O', 'email': 'member@example.invalid', 'total_attendance_seconds': 600}], [{
            'occurrence_id': 'O', 'learner_profile_id': 7, 'learner_email': 'member@example.invalid',
            'learner_name': 'Member', 'attendance_status': 'absent', 'attended_seconds': 0,
        }], [], []]
        result = self.ns['result_rows']({'id': 'S', 'module_catalogue_id': 'M'})[0]
        self.assertEqual([row['email'] for row in result['unmatchedAttendance']], ['member@example.invalid'])

    def test_learner_read_does_not_query_other_learner_addresses(self):
        self.ns['read'].side_effect = [[{
            'id': 'O', 'session_number': 1, 'status': 'scheduled', 'scheduled_start': '2026-10-07T10:00Z',
            'scheduled_end': '2026-10-07T12:00Z',
        }], [], [], [], []]
        result = self.ns['result_rows']({'id': 'S'}, email='member@example.invalid')[0]
        self.ns['known_learner_emails'].assert_not_called()
        self.assertEqual(result['unmatchedAttendance'], [])

    def test_duplicate_saved_email_keeps_presence_and_fills_missing_identity(self):
        self.ns['apply_recovery'] = lambda rows: None
        present = {'occurrence_id': 'O', 'learner_profile_id': 7, 'learner_email': ' A@EXAMPLE.INVALID ',
                   'learner_name': 'Learner', 'attendance_status': 'present', 'attended_seconds': 240}
        absent = {'occurrence_id': 'O', 'learner_profile_id': None, 'learner_email': 'a@example.invalid',
                  'learner_name': 'Learner Example', 'attendance_status': 'absent', 'attended_seconds': 0}
        for register in ([present, absent], [absent, present]):
            with self.subTest(register=register):
                self.ns['read'].side_effect = [[{
                    'id': 'O', 'session_number': 1, 'status': 'completed',
                    'attendance_report_id': 'R', 'actual_end': '2026-09-16T10:00Z',
                    'scheduled_start': '2026-09-16T09:00Z', 'scheduled_end': '2026-09-16T10:00Z',
                }], [], register, [], []]
                session = self.ns['result_rows']({'id': 'S', 'module_catalogue_id': 'M'})[0]
                self.assertEqual(len(session['attendance']), 1)
                row = session['attendance'][0]
                self.assertEqual((row['attendance'], row['seconds'], row['name']), (1, 240, 'Learner Example'))
                self.assertEqual(session['attendanceCandidates'], [{
                    'learnerProfileId': 7, 'email': 'a@example.invalid', 'name': 'Learner Example',
                }])
        self.assertEqual(absent['attendance_status'], 'absent')
        self.assertIsNone(absent['learner_profile_id'])

    def test_replaced_session_uses_destination_module_roster(self):
        self.ns['apply_recovery'] = lambda rows: None
        self.ns['replaced_module_register_rows'].return_value = [{
            'source_occurrence_id': 'O', 'occurrence_id': 'DEST-O', 'learner_profile_id': 33,
            'learner_email': 'destination@example.invalid', 'learner_name': 'Destination Learner',
            'attendance_status': 'present', 'attended_seconds': 240,
        }]
        self.ns['read'].side_effect = [[{
            'id': 'O', 'session_number': 1, 'status': 'completed', 'attendance_report_id': 'R',
            'actual_end': '2026-09-16T10:00Z', 'scheduled_start': '2026-09-16T09:00Z',
            'scheduled_end': '2026-09-16T10:00Z',
        }], [{
            'id': 'A', 'occurrence_id': 'O', 'email': 'destination@example.invalid',
            'display_name': 'Destination Learner', 'total_attendance_seconds': 240,
        }], [{
            'occurrence_id': 'O', 'learner_profile_id': 1, 'learner_email': 'source@example.invalid',
            'learner_name': 'Source Learner', 'attendance_status': 'absent', 'attended_seconds': 0,
        }], [], []]

        rows = self.ns['result_rows'](
            {'id': 'S', 'module_catalogue_id': 'SOURCE'}, session_number=1,
            module_catalogue_id='DEST',
        )

        self.assertEqual([person['email'] for person in rows[0]['attendance']], ['destination@example.invalid'])
        self.assertEqual(rows[0]['attendance'][0]['status'], 'present')
        self.assertEqual(rows[0]['attendance'][0]['seconds'], 240)
        self.assertEqual(rows[0]['attendanceCandidates'][0]['learnerProfileId'], 33)
        self.assertNotIn('source@example.invalid', json.dumps(rows, default=str))
        self.ns['replaced_module_register_rows'].assert_called_once_with('DEST', ['O'])

    def test_shared_learner_uses_reviewed_destination_identity_without_exposing_other_learners(self):
        self.ns['replaced_module_register_rows'].return_value = [
            {'source_occurrence_id': 'O', 'learner_profile_id': 33,
             'learner_email': 'destination@example.invalid', 'learner_name': 'Destination Learner',
             'attendance_status': 'absent', 'attended_seconds': 0},
            {'source_occurrence_id': 'O', 'learner_profile_id': 34,
             'learner_email': 'other@example.invalid', 'learner_name': 'Other Learner',
             'attendance_status': 'absent', 'attended_seconds': 0},
        ]
        self.ns['attendance_identity_link_rows'].return_value = [
            {'occurrence_id': 'O', 'attendance_row_id': 'A', 'canonical_email': 'destination@example.invalid'}]
        self.ns['read'].side_effect = [[{
            'id': 'O', 'session_number': 1, 'status': 'completed', 'attendance_report_id': 'R',
            'actual_end': '2026-09-16T10:00Z', 'scheduled_start': '2026-09-16T09:00Z',
            'scheduled_end': '2026-09-16T10:00Z',
        }], [{
            'id': 'A', 'occurrence_id': 'O', 'email': '',
            'display_name': 'Guest device', 'total_attendance_seconds': 7302,
        }], [], []]
        rows = self.ns['result_rows'](
            {'id': 'S', 'module_catalogue_id': 'SOURCE', 'learner_shared_module_ids': ['DEST']},
            email='destination@example.invalid', attendance_only=True)
        person = rows[0]['attendance'][0]
        self.assertEqual((person['rawStatus'], person['seconds']), ('present', 7302))
        self.assertEqual(len(rows[0]['attendance']), 1)
        self.assertEqual(rows[0]['attendanceCandidates'], [])
        self.assertEqual(rows[0]['unmatchedAttendance'], [])
        self.assertEqual(rows[0]['artifacts'], [])
        self.assertNotIn('other@example.invalid', json.dumps(rows, default=str))
        self.ns['replaced_module_register_rows'].assert_called_once_with('DEST', ['O'])

    def test_destination_alias_link_validates_and_recalculates_destination_module(self):
        req = self.req('staff', method='POST')
        req.body = b'{"aliasEmail":"guest@example.invalid","learnerProfileId":33,"moduleId":"DEST"}'
        self.ns['replaced_module_register_rows'].return_value = [{
            'source_occurrence_id': 'O', 'occurrence_id': 'DEST-O', 'learner_profile_id': 33,
            'learner_email': 'destination@example.invalid', 'learner_name': 'Destination Learner',
        }]
        self.ns['read'].side_effect = [
            [{'id': 'O', 'module_catalogue_id': 'SOURCE'}],
            [{'id': 'A', 'occurrence_id': 'O', 'display_name': 'Guest', 'email': 'guest@example.invalid'}],
            [],
        ]
        attendance = types.ModuleType('learner_api.teams_attendance')
        attendance.sync_verified_teams_attendance_reporting = Mock(return_value=1)
        with patch.dict(sys.modules, {'learner_api.teams_attendance': attendance}):
            response = self.ns['link_attendance_alias'](req, 'S', 1)

        self.assertEqual(response.status_code, 200)
        sql, params = next(call.args for call in self.cursor.execute.call_args_list if 'INSERT INTO curriculum.live_session_attendance_identity_rules' in call.args[0])
        self.assertEqual(params[:5], ['DEST', 'email', 'guest@example.invalid', 33, 'destination@example.invalid'])
        attendance.sync_verified_teams_attendance_reporting.assert_called_once_with(module_refs=['DEST'])

    def account_check_rows(self, identity):
        from curriculum_api.attendance_identity import identity_check, staff_roles
        self.ns.update(identity_check=identity_check, staff_roles=staff_roles,
                       module_tutor_emails=Mock(return_value=['tutor@example.invalid']),
                       college_tenant_id=Mock(return_value='HOME'))
        self.ns['apply_recovery'] = lambda rows: None
        self.ns['read'].side_effect = [[{
            'id': 'O', 'session_number': 1, 'status': 'completed', 'attendance_report_id': 'R',
            'actual_end': '2026-09-16T10:00Z', 'scheduled_start': '2026-09-16T09:00Z',
            'scheduled_end': '2026-09-16T10:00Z',
        }], [{
            'id': 'LEARNER', 'occurrence_id': 'O', 'email': 'learner@example.invalid', 'role': 'Attendee',
            'total_attendance_seconds': 240,
            'raw_data': {'identity': {'id': 'OID-L', 'displayName': 'Learner', 'tenantId': 'HOME'}},
        }, {
            'id': 'TUTOR', 'occurrence_id': 'O', 'email': 'tutor@example.invalid', 'role': 'Presenter',
            'total_attendance_seconds': 3600,
            'raw_data': {'identity': {'id': 'OID-T', 'displayName': 'Tutor', 'tenantId': 'HOME'}},
        }, {
            'id': 'ANON', 'occurrence_id': 'O', 'email': '', 'role': 'Attendee', 'display_name': 'Module Learner',
            'total_attendance_seconds': 60,
            'raw_data': {'identity': {'id': 'ANON-1', 'displayName': 'Module Learner', 'tenantId': None}},
        }], [{
            'occurrence_id': 'O', 'learner_profile_id': 7,
            'learner_email': 'learner@example.invalid', 'learner_name': 'Module Learner',
            'attendance_status': 'present', 'attended_seconds': 240,
        }], [], []]
        return self.ns['result_rows']({'id': 'S', 'module_catalogue_id': 'M'}, session_number=1, identity=identity)

    def test_staff_account_check_is_added_without_changing_the_register(self):
        plain = self.account_check_rows(False)
        checked = self.account_check_rows(True)
        self.assertNotIn('identityCheck', plain[0])
        self.assertEqual({k: v for k, v in checked[0].items() if k != 'identityCheck'}, plain[0])
        people = {person['name']: person for person in checked[0]['identityCheck']['participants']}
        self.assertEqual(people['Tutor']['roles'], ['Tutor'])
        self.assertEqual(people['Tutor']['status'], 'matched')
        # The register's saved exact-name rule counts the anonymous row for the
        # learner, so the check flags them: a name is not proof of identity.
        learner = people['Module Learner']
        self.assertEqual(learner['expectedEmail'], 'learner@example.invalid')
        self.assertEqual(learner['linkedBy'], ['email', 'name'])
        self.assertEqual(learner['status'], 'unverified-guest')
        self.assertEqual([account['status'] for account in learner['accounts']], ['unverified-guest', 'matched'])
        self.assertIn('not proof of identity', learner['reason'])
        self.assertNotIn('raw_data', json.dumps(checked, default=str))

    def test_learner_results_never_carry_the_account_check(self):
        self.ns['attendance_alias_rows'] = Mock(return_value=[])
        rows = self.account_check_rows(True)
        self.ns['read'].side_effect = None
        self.assertIn('identityCheck', rows[0])
        self.ns['read'].side_effect = [[{'id': 'O', 'session_number': 1, 'status': 'completed', 'attendance_report_id': 'R',
            'actual_end': '2026-09-16T10:00Z', 'scheduled_start': '2026-09-16T09:00Z', 'scheduled_end': '2026-09-16T10:00Z'}],
            [], [], []]
        own = self.ns['result_rows']({'id': 'S'}, session_number=1, email='learner@example.invalid', identity=True)
        self.assertNotIn('identityCheck', own[0])

    def test_different_account_with_unique_name_now_matches_module_learner(self):
        self.ns['apply_recovery'] = lambda rows: None
        self.ns['read'].side_effect = [[{
            'id': 'O', 'session_number': 1, 'status': 'completed', 'attendance_report_id': 'R',
            'actual_end': '2026-09-16T10:00Z', 'scheduled_start': '2026-09-16T09:00Z',
            'scheduled_end': '2026-09-16T10:00Z',
        }], [{
            'id': 'GUEST', 'occurrence_id': 'O', 'email': 'other@example.invalid',
            'display_name': 'Module Learner', 'role': 'Attendee', 'total_attendance_seconds': 600,
        }], [{
            'occurrence_id': 'O', 'learner_profile_id': 7,
            'learner_email': 'learner@example.invalid', 'learner_name': 'Module Learner',
            'attendance_status': 'absent', 'attended_seconds': 0,
        }], [], []]

        rows = self.ns['result_rows']({'id': 'S', 'module_catalogue_id': 'M'}, session_number=1)

        self.assertEqual([person['email'] for person in rows[0]['attendance']], ['learner@example.invalid'])
        # Approved expansion: a different email no longer blocks unique name evidence.
        self.assertEqual(rows[0]['unmatchedAttendance'], [])
        self.assertEqual(rows[0]['attendance'][0]['status'], 'present')
        self.assertEqual(rows[0]['attendance'][0]['seconds'], 600)
        self.assertTrue(rows[0]['linkedIdentities'][0]['automatic'])
        self.assertEqual(rows[0]['linkedIdentities'][0]['identityKind'], 'email')
        self.assertEqual(rows[0]['attendanceCandidates'][0]['learnerProfileId'], 7)

    def test_launch_expectations_are_scoped_to_the_clicked_occurrence(self):
        functions(ROOT / 'session_results.py', {'launch_expectations'}, self.ns)
        self.ns['read'].return_value = [{'live_session_id': 'S', 'occurrence_id': 'O2', 'email': 'a@example.invalid'}]
        series, occurrences = self.ns['launch_expectations'](['S'], ['a@example.invalid'])
        self.assertEqual(series['S'], {'a@example.invalid'})
        self.assertEqual(occurrences['O1'], set())
        self.assertEqual(occurrences['O2'], {'a@example.invalid'})
        self.assertEqual(self.ns['read'].call_args.args[1], [['S'], ['a@example.invalid']])

    def test_queue_returns_202_without_graph_and_deduplicates(self):
        self.ns['read'].return_value = [{'id': 'S'}]
        self.cursor.execute.side_effect = lambda *args: self.ns['start_requested_sync'].assert_not_called()
        self.assertEqual(self.ns['queue_sync'](self.req(method='POST'), series_id='S').status_code, 202)
        query, params = self.cursor.execute.call_args.args
        self.assertIn("state NOT IN ('running','queued')", query)
        self.assertEqual(params, ['S'])
        self.ns['start_requested_sync'].assert_called_once_with('S')

    def test_request_start_failure_is_not_reported_as_success(self):
        self.ns['read'].return_value = [{'id': 'S'}]
        self.ns['start_requested_sync'].side_effect = RuntimeError('Cannot start thread')
        with self.assertLogs('test', level='ERROR'):
            response = self.ns['queue_sync'](self.req(method='POST'), series_id='S')
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response['code'], 'session_sync_start_failed')
        self.assertNotIn('state', response)

    def test_only_staff_can_wake_requested_worker(self):
        for role in (None, 'learner', 'employer'):
            response = self.ns['queue_sync'](self.req(role, method='POST'), series_id='S')
            self.assertIn(response.status_code, (401, 403))
        self.ns['start_requested_sync'].assert_not_called()
        self.cursor.execute.assert_not_called()

    def test_session_status_reads_only_its_series_without_starting_work(self):
        job = {'live_session_id': 'S', 'state': 'failed', 'last_error': 'Retry required'}
        self.ns['read'].side_effect = [[{'id': 'S'}], [job]]
        self.ns['result_rows'] = Mock(return_value=[{'id': 'O', 'sessionNumber': 12}])
        response = self.ns['admin_session'](self.req(), series_id='S', session_number=12)
        self.assertEqual(response['job'], job)
        self.assertEqual(self.ns['read'].call_args.args[1], ['S'])
        # identity=True adds the read-only account check; it starts no work either.
        self.ns['result_rows'].assert_called_once_with({'id': 'S'}, session_number=12, identity=True)
        self.ns['start_requested_sync'].assert_not_called()

    def test_missing_job_table_does_not_hide_saved_session(self):
        self.ns['read'].side_effect = [[{'id': 'S'}], self.missing_archive()]
        self.ns['result_rows'] = Mock(return_value=[{'id': 'O'}])
        response = self.ns['admin_session'](self.req(), series_id='S', session_number=1)
        self.assertEqual(response['sessions'], [{'id': 'O'}])
        self.assertIsNone(response['job'])

    def missing_archive(self):
        cause = Exception('Missing archive table')
        cause.sqlstate = '42P01'
        error = self.ns['DatabaseError']('Storage unavailable')
        error.__cause__ = cause
        return error

    def test_module_index_retains_sessions_when_sync_setup_is_missing(self):
        self.ns['read'].side_effect = [[{'id': 'S', 'module_title': 'Example'}],
            [{'id': 'O', 'seriesId': 'S', 'sessionNumber': 1, 'startsAt': None,
              'endsAt': None, 'syncedAt': None, 'reportReady': True, 'fileCount': 2}], self.missing_archive()]
        response = self.ns['module_results'](self.req(), module_id='M')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['series'][0]['sessions'][0]['id'], 'O')
        self.assertFalse(response['syncAvailable'])
        self.assertIn('needs setup', response['warning'])
        self.assertEqual(response['jobs'], [])
        self.assertEqual(self.ns['read'].call_args.args[1], [['S']])
        self.cursor.execute.assert_not_called()

    def test_module_index_names_each_session_by_its_linked_item(self):
        self.ns['read'].side_effect = [[{'id': 'S', 'module_title': 'Example'}],
            [{'id': 'O1', 'seriesId': 'S', 'sessionNumber': 1, 'startsAt': None, 'endsAt': None, 'syncedAt': None, 'reportReady': True, 'fileCount': 2},
             {'id': 'O2', 'seriesId': 'S', 'sessionNumber': 2, 'startsAt': None, 'endsAt': None, 'syncedAt': None, 'reportReady': False, 'fileCount': 0}], []]
        self.ns['linked_session_items'].return_value = {('S', 1): {'title': 'Week 01 | Join the LIVE session', 'week': None, 'weekTitle': 'Pricing'}}
        response = self.ns['module_results'](self.req(), module_id='M')
        sessions = response['series'][0]['sessions']
        self.assertEqual([item['itemTitle'] for item in sessions], ['Week 01 | Join the LIVE session', None])
        self.assertEqual([item['itemWeekTitle'] for item in sessions], ['Pricing', None])
        self.assertEqual([(item['id'], item['seriesId'], item['sessionNumber']) for item in sessions],
                         [('O1', 'S', 1), ('O2', 'S', 2)])
        self.ns['linked_session_items'].assert_called_once_with(['S'])
        # A failed name lookup never hides the sessions.
        self.ns['read'].side_effect = [[{'id': 'S', 'module_title': 'Example'}],
            [{'id': 'O1', 'seriesId': 'S', 'sessionNumber': 1, 'startsAt': None, 'endsAt': None, 'syncedAt': None, 'reportReady': True, 'fileCount': 2}], []]
        self.ns['linked_session_items'].side_effect = self.ns['DatabaseError']('names unavailable')
        self.ns['log'] = Mock()
        response = self.ns['module_results'](self.req(), module_id='M')
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response['series'][0]['sessions'][0]['itemTitle'])

    def test_module_index_does_not_hide_other_database_failures(self):
        self.ns['read'].side_effect = [[{'id': 'S', 'module_title': 'Example'}], [], self.ns['DatabaseError']('Read failed')]
        with self.assertLogs('test', level='ERROR'):
            response = self.ns['module_results'](self.req(), module_id='M')
        self.assertEqual(response.status_code, 503)
        self.assertNotIn('series', response)

    def test_missing_archive_preserves_attendance_and_known_file_metadata(self):
        self.ns['apply_recovery'] = Mock()
        self.ns['read'].side_effect = [[{'id': 'O', 'session_number': 1, 'status': 'completed',
            'attendance_report_id': 'R', 'actual_end': '2026-09-16T10:00Z',
            'scheduled_start': '2026-09-16T09:00Z', 'scheduled_end': '2026-09-16T10:00Z'}],
            [{'occurrence_id': 'O', 'email': 'a@example.invalid', 'total_attendance_seconds': 240}],
            [{'occurrence_id': 'O', 'learner_profile_id': 7, 'learner_email': 'a@example.invalid',
              'learner_name': 'Learner A', 'attendance_status': 'present', 'attended_seconds': 240}], [],
            self.missing_archive(), [{'id': 'A', 'occurrence_id': 'O', 'artifact_type': 'recording',
            'created_datetime': None, 'archive_status': None, 'transcript_text': None}]]
        rows = self.ns['result_rows']({'id': 'S', 'attendees': ['a@example.invalid']}, session_number=1)
        self.assertFalse(rows[0]['archiveReady'])
        self.assertEqual(rows[0]['attendance'][0]['attendance'], 1)
        self.assertEqual(rows[0]['artifacts'][0]['state'], 'pending')
        self.assertNotIn('url', rows[0]['artifacts'][0])
        self.ns['apply_recovery'].assert_called_once_with(rows)
        self.assertEqual(self.ns['read'].call_args.args[1], [['O']])
        self.cursor.execute.assert_not_called()

    def test_cutover_file_list_does_not_advertise_a_ready_azure_archive_as_playable(self):
        self.ns['apply_recovery'] = Mock()
        self.ns['read'].side_effect = [[{'id': 'O', 'session_number': 7, 'status': 'completed',
            'scheduled_start': '2026-11-06T09:00Z', 'scheduled_end': '2026-11-06T11:00Z'}],
            [], [], [], [{'id': 'A', 'occurrence_id': 'O', 'artifact_type': 'recording',
                         'created_datetime': None, 'archive_status': 'ready', 'transcript_text': None,
                         'metadata': {}}]]
        rows = self.ns['result_rows']({'id': 'S', 'attendees': []}, session_number=7)
        artifact = rows[0]['artifacts'][0]
        self.assertEqual((artifact['state'], artifact['playbackProvider']), ('pending', 'bunny'))
        self.cursor.execute.assert_not_called()

    def test_missing_archive_queue_never_claims_success(self):
        self.ns['read'].return_value = [{'id': 'S'}]
        self.cursor.execute.side_effect = self.missing_archive()
        response = self.ns['queue_sync'](self.req(method='POST'), series_id='S')
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response['code'], 'session_archive_setup_required')
        self.assertNotIn('state', response)
        self.ns['start_requested_sync'].assert_not_called()

    def test_pending_file_cannot_be_downloaded(self):
        self.ns['read'].return_value = [{'status': 'pending'}]
        self.assertEqual(self.ns['stored_content'](self.req(), 'S', 'A').status_code, 409)

    def test_file_signing_scoped_read_only_private_url(self):
        storage = types.ModuleType('learner_api.evidence_storage')
        storage.get_read_sas = Mock(return_value='https://storage.invalid/private/read')
        with patch.dict(sys.modules, {'learner_api.evidence_storage': storage}):
            self.ns['read'].return_value = [{'status': 'ready', 'artifact_type': 'recording', 'container': 'session-recordings', 'blob_name': 'M/G/S/file.mp4'}]
            response = self.ns['stored_content'](self.req(), 'S', 'A')
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Cache-Control'], 'private, no-store')
        self.assertEqual(self.ns['read'].call_args.args[1], ['A', 'S'])
        storage.get_read_sas.assert_called_once_with('session-recordings', 'M/G/S/file.mp4', ttl_minutes=240,
            content_type='video/mp4', content_disposition='inline')

    def test_staff_download_signs_an_attachment_name_into_the_private_url(self):
        storage = types.ModuleType('learner_api.evidence_storage')
        storage.get_read_sas = Mock(return_value='https://storage.invalid/private/read')
        self.ns['recording_download_name'] = Mock(return_value='Module-session-1-2026-09-07.mp4')
        req = self.req(); req.GET = {'download': '1'}
        with patch.dict(sys.modules, {'learner_api.evidence_storage': storage}):
            self.ns['read'].return_value = [{'status': 'ready', 'artifact_type': 'recording', 'container': 'session-recordings', 'blob_name': 'M/G/S/file.mp4'}]
            response = self.ns['stored_content'](req, 'S', 'A')
        self.assertEqual(response.status_code, 302)
        storage.get_read_sas.assert_called_once_with('session-recordings', 'M/G/S/file.mp4', ttl_minutes=240,
            content_type='video/mp4', content_disposition='attachment; filename="Module-session-1-2026-09-07.mp4"')

    def test_bunny_recording_resolves_authorized_iframe_without_azure_signing(self):
        bunny = types.ModuleType('curriculum_api.session_bunny')
        bunny.recording_player = Mock(return_value='https://player.mediadelivery.net/embed/798153/synthetic')
        self.ns['read'].return_value = [{'status': 'ready', 'artifact_type': 'recording',
            'metadata': {'lmsBunnyRecording': {'state': 'ready', 'libraryId': '798153', 'videoId': 'synthetic'}}}]
        req = self.req(); req.GET = {'format': 'player'}
        with patch.dict(sys.modules, {'curriculum_api.session_bunny': bunny}):
            response = self.ns['stored_content'](req, 'S', 'A')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['provider'], 'bunny')
        self.assertEqual(response['Cache-Control'], 'private, no-store')
        self.assertEqual(self.ns['read'].call_args.args[1], ['A', 'S'])
        bunny.recording_player.assert_called_once()

    def test_bunny_pending_never_falls_back_to_retained_azure_video(self):
        self.ns['read'].return_value = [{'status': 'ready', 'artifact_type': 'recording',
            'container': 'session-recordings', 'blob_name': 'old.mp4',
            'metadata': {'lmsBunnyRecording': {'state': 'pending'}}}]
        self.assertEqual(self.ns['stored_content'](self.req(), 'S', 'A').status_code, 409)

    def test_cutover_recording_without_bunny_pointer_cannot_sign_an_azure_video(self):
        storage = types.ModuleType('learner_api.evidence_storage')
        storage.get_read_sas = Mock(side_effect=AssertionError('Azure playback forbidden after cutover'))
        for day in ('2026-11-05T00:00:00Z', '2026-11-06T09:00:00Z'):
            with self.subTest(day=day), patch.dict(sys.modules, {'learner_api.evidence_storage': storage}):
                self.ns['read'].return_value = [{'status': 'ready', 'artifact_type': 'recording',
                    'scheduled_start': day, 'metadata': {}, 'container': 'session-recordings',
                    'blob_name': '798153/saved-bunny-video'}]
                response = self.ns['stored_content'](self.req(), 'S', 'A')
            self.assertEqual(response.status_code, 409)
        storage.get_read_sas.assert_not_called()

    def personal_session_reader(self):
        namespace = {'__package__': 'learner_api', 'copy': copy, 're': re}
        functions(ROOT.parent / 'learner_api/personal_learning_reads.py', {'session_read'}, namespace)
        personal = types.ModuleType('learner_api.personal_learning')
        functions(ROOT.parent / 'learner_api/personal_learning.py', {'ensure_open'}, personal.__dict__)
        results = types.ModuleType('curriculum_api.session_results')
        results.read = self.ns['read']
        results.result_rows = self.ns['result_rows']
        results.stored_content = self.ns['stored_content']
        bunny = types.ModuleType('curriculum_api.session_bunny')
        bunny.recording_player = Mock(return_value='https://player.mediadelivery.net/embed/798153/synthetic')
        modules = patch.dict(sys.modules, {'learner_api.personal_learning': personal,
            'curriculum_api.session_results': results, 'curriculum_api.session_bunny': bunny})
        modules.start(); self.addCleanup(modules.stop)
        context = {'id': 'pl.7.preview.MOD-A', 'module_id': 'MOD-A', 'mode': 'preview'}
        detail = {'learningAccess': {'blocked': False},
            'components': [{'teamsLiveSessionId': 'S', 'teamsSessionNumber': 7}]}
        self.ns['read'].side_effect = [[{'id': 'S'}], [{'session_number': 7}],
            [{'id': 'A', 'artifact_type': 'recording'}],
            [{'status': 'ready', 'artifact_type': 'recording',
              'metadata': {'lmsBunnyRecording': {'state': 'ready', 'videoId': 'synthetic'}}}]]
        return namespace['session_read'], context, detail, bunny.recording_player

    def test_personal_course_bunny_player_returns_json_in_every_mode(self):
        for mode in ('preview', 'study', 'all'):
            with self.subTest(mode=mode):
                reader, context, detail, player = self.personal_session_reader()
                context.update(mode=mode, id=f'pl.7.{mode}.MOD-A')
                path = f"/learner_api/session-results/commercial/{context['id']}/S/artifacts/A/"
                request = self.req(); request.GET = {'path': path + '?format=player'}
                response = reader(request, context, detail, path, {'format': 'player'})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response['provider'], 'bunny')
                self.assertEqual(response['url'], player.return_value)
                self.assertEqual(response['Cache-Control'], 'private, no-store')
                self.assertEqual(request.GET, {'path': path + '?format=player'})
                self.assertEqual(self.ns['read'].call_args_list[-4].args[1], ['S', 'MOD-A'])

    def test_personal_course_bunny_player_rejects_unassigned_session(self):
        reader, context, detail, player = self.personal_session_reader()
        self.ns['read'].side_effect = [[{'id': 'S'}], [{'session_number': 99}]]
        path = f"/learner_api/session-results/commercial/{context['id']}/S/artifacts/A/"
        with self.assertRaisesRegex(LookupError, 'File not found in this course'):
            reader(self.req(), context, detail, path, {'format': 'player'})
        player.assert_not_called()
        self.assertEqual(self.ns['read'].call_count, 2)

    def test_personal_course_bunny_player_keeps_hidden_recordings_private(self):
        reader, context, detail, player = self.personal_session_reader()
        self.ns['read'].side_effect = [[{'id': 'S'}], [{'session_number': 7}],
            [{'id': 'A', 'artifact_type': 'recording', 'metadata': {'lmsHiddenFromLearners': True}}]]
        path = f"/learner_api/session-results/commercial/{context['id']}/S/artifacts/A/"
        response = reader(self.req(), context, detail, path, {'format': 'player'})
        self.assertEqual(response.status_code, 404)
        player.assert_not_called()
        self.assertEqual(self.ns['read'].call_count, 3)

    def test_personal_course_player_preserves_the_cohort_access_gate(self):
        reader, context, detail, player = self.personal_session_reader()
        detail['learningAccess'] = {'blocked': True, 'startDate': '2027-01-01'}
        path = f"/learner_api/session-results/commercial/{context['id']}/S/artifacts/A/"
        with self.assertRaises(PermissionError):
            reader(self.req(), context, detail, path, {'format': 'player'})
        self.ns['read'].assert_not_called()
        player.assert_not_called()

    def test_personal_course_native_video_request_keeps_its_redirect(self):
        reader, context, detail, player = self.personal_session_reader()
        path = f"/learner_api/session-results/commercial/{context['id']}/S/artifacts/A/"
        response = reader(self.req(), context, detail, path, {})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['location'], player.return_value)

    def test_personal_course_transcript_formats_are_preserved(self):
        for format in ('txt', 'cues'):
            with self.subTest(format=format):
                reader, context, detail, player = self.personal_session_reader()
                cues = [{'start': 1, 'end': 3, 'speaker': '', 'text': 'Saved words'}]
                self.ns['read'].side_effect = [[{'id': 'S'}], [{'session_number': 7}],
                    [{'id': 'T', 'artifact_type': 'transcript'}],
                    [{'status': 'ready', 'artifact_type': 'transcript', 'transcript_text': 'Saved words',
                      'metadata': {'lmsTranscriptTimeline': {'version': 1, 'cues': cues}}}]]
                path = f"/learner_api/session-results/commercial/{context['id']}/S/artifacts/T/"
                response = reader(self.req(), context, detail, path, {'format': format})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response['cues'] if format == 'cues' else response.content,
                                 cues if format == 'cues' else 'Saved words')
                player.assert_not_called()

    def test_staff_resolves_inline_and_download_urls_without_exposing_unauthenticated_file(self):
        storage = types.ModuleType('learner_api.evidence_storage')
        storage.get_read_sas = Mock(return_value='https://storage.invalid/private/read')
        self.ns['read'].return_value = [{'status': 'ready', 'artifact_type': 'recording',
            'container': 'session-recordings', 'blob_name': 'M/G/S/file.mp4'}]
        req = self.req(); req.GET = {'resolve': '1'}
        with patch.dict(sys.modules, {'learner_api.evidence_storage': storage}):
            response = self.ns['stored_content'](req, 'S', 'A')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['url'], 'https://storage.invalid/private/read')
        self.assertEqual(response['Cache-Control'], 'private, no-store')
        storage.get_read_sas.assert_called_once_with('session-recordings', 'M/G/S/file.mp4', ttl_minutes=240,
            content_type='video/mp4', content_disposition='inline')

    def test_timed_cues_are_read_from_database_without_signing_or_fetching_storage(self):
        cues = [{'start': 1, 'end': 3, 'speaker': 'Speaker', 'text': 'Saved words'}]
        self.ns['read'].return_value = [{'status': 'ready', 'artifact_type': 'transcript',
            'metadata': {'lmsTranscriptTimeline': {'version': 1, 'cues': cues}}}]
        req = self.req(); req.GET = {'format': 'cues'}
        response = self.ns['stored_content'](req, 'S', 'T')
        self.assertEqual(response['cues'], cues)
        self.assertEqual(response['Cache-Control'], 'private, no-store')
        self.cursor.execute.assert_not_called()
        self.ns['read'].return_value[0]['metadata'] = {}
        self.assertEqual(self.ns['stored_content'](req, 'S', 'T').status_code, 409)

    def join(self, series=None, occurrence=None, components=(), learner=None):
        """Call learner_join with a real link check, for one occurrence of series S."""
        from curriculum_api.teams_calendar_checks import safe_teams_join_url
        checks = types.ModuleType('curriculum_api.teams_calendar_checks'); checks.safe_teams_join_url = safe_teams_join_url
        learner = learner or types.SimpleNamespace(email=' A@example.invalid ')
        series = {'id': 'S', 'status': 'active', 'module_catalogue_id': 'MOD', 'join_url': '', **(series or {})}
        self.ns['learner_series'] = lambda *args: (learner, series)
        occurrence = {'id': 'O', 'session_number': 1, 'status': 'scheduled', 'scheduled_end': '2026-09-16T13:00Z',
                      'join_url': 'https://teams.microsoft.com/meet/original', **(occurrence or {})}
        self.ns['read'].side_effect = [[occurrence], list(components)]
        with patch.dict(sys.modules, {'curriculum_api.teams_calendar_checks': checks}):
            return self.ns['learner_join'](self.req('learner'), kind='commercial', learner_id=7, series_id='S', session_number=1)

    def assertJoinError(self, response, reason):
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['location'], f'/learner/attendance/commercial/7?joinError={reason}')
        self.cursor.execute.assert_not_called()

    def test_expired_join_returns_to_attendance_without_launch_write(self):
        self.assertJoinError(self.join(occurrence={'status': 'completed', 'scheduled_end': '2026-09-16T10:00Z'}), 'ended')

    def test_join_records_context_not_presence(self):
        response = self.join()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['location'], 'https://teams.microsoft.com/meet/original')
        query, params = self.cursor.execute.call_args.args
        self.assertIn('live_session_join_launches', query)
        self.assertNotIn('attendance_status', query)
        self.assertEqual(params[1:], ['S', 'O', 'a@example.invalid'])

    def test_join_opens_before_the_start_until_the_end(self):
        # Only an ended session is refused; Teams holds early arrivals in the lobby.
        response = self.join(occurrence={'scheduled_start': '2026-09-16T12:10Z', 'scheduled_end': '2026-09-16T13:00Z'})
        self.assertEqual(response['location'], 'https://teams.microsoft.com/meet/original')

    def test_replaced_teams_link_wins_over_the_meetings_own(self):
        components = [
            {'module_catalogue_id': 'MOD', 'series_id': 'S', 'session_number': '2',
             'link_override': 'https://teams.microsoft.com/meet/other-week'},
            {'module_catalogue_id': 'MOD', 'series_id': 'S', 'session_number': '1',
             'link_override': 'https://teams.microsoft.com/meet/replaced',
             'teams_meeting_url': 'https://teams.microsoft.com/meet/replaced'},
        ]
        response = self.join(components=components)
        self.assertEqual(response['location'], 'https://teams.microsoft.com/meet/replaced')
        components_query, params = self.ns['read'].call_args.args
        self.assertIn("settings_json->>'liveSessionLinkOverride'", components_query)
        self.assertNotIn('c.settings_json,', components_query)
        self.assertEqual(params, [['MOD']])

    def test_unsafe_override_and_stale_component_link_do_not_replace_the_meeting(self):
        components = [{'module_catalogue_id': 'MOD', 'occurrence_id': 'O', 'link_override': 'https://evil.example/meet',
                       'teams_meeting_url': 'https://teams.microsoft.com/meet/stale'}]
        self.assertEqual(self.join(components=components)['location'], 'https://teams.microsoft.com/meet/original')
        # The component's ordinary link is used only when the meeting rows have none.
        response = self.join(occurrence={'join_url': ''}, components=components)
        self.assertEqual(response['location'], 'https://teams.microsoft.com/meet/stale')

    def test_shared_duplicate_joins_through_its_own_replaced_link_by_position(self):
        components = [
            {'module_catalogue_id': 'MOD', 'series_id': 'S', 'session_number': '2'},
            {'module_catalogue_id': 'MOD', 'series_id': 'S', 'session_number': '1'},
            {'module_catalogue_id': 'ALIAS', 'link_override': 'https://teams.microsoft.com/meet/alias-week-1'},
            {'module_catalogue_id': 'ALIAS', 'link_override': 'https://teams.microsoft.com/meet/alias-week-2'},
        ]
        response = self.join(series={'learner_shared_module_ids': ['ALIAS']}, components=components)
        self.assertEqual(response['location'], 'https://teams.microsoft.com/meet/alias-week-2')
        self.assertEqual(self.ns['read'].call_args.args[1], [['MOD', 'ALIAS']])

    def test_failed_launch_record_still_sends_the_learner_to_teams(self):
        self.cursor.execute.side_effect = self.ns['DatabaseError']('launch table unavailable')
        with self.assertLogs('test', 'WARNING'):
            response = self.join()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['location'], 'https://teams.microsoft.com/meet/original')

    def test_learner_without_email_still_joins(self):
        response = self.join(learner=types.SimpleNamespace(email=None))
        self.assertEqual(response['location'], 'https://teams.microsoft.com/meet/original')
        self.cursor.execute.assert_not_called()

    def test_join_failures_return_to_the_attendance_page(self):
        self.ns['learner_series'] = lambda *args: (None, None)
        self.assertJoinError(self.ns['learner_join'](self.req('learner'), kind='commercial', learner_id=7,
                                                     series_id='S', session_number=1), 'not-found')
        self.assertJoinError(self.join(series={'status': ' Cancelled '}), 'unavailable')
        self.assertJoinError(self.join(series={'status': 'canceled'}), 'unavailable')
        self.assertJoinError(self.join(occurrence={'status': 'Deleted'}), 'unavailable')
        self.assertJoinError(self.join(occurrence={'join_url': 'https://evil.example/meet'}), 'unavailable')
        self.ns['read'].side_effect = self.ns['DatabaseError']('offline')
        with self.assertLogs('test', 'ERROR'):
            response = self.ns['learner_join'](self.req('learner'), kind='commercial', learner_id=7, series_id='S', session_number=1)
        self.assertJoinError(response, 'unavailable')

    def learner_series(self, assigned, shared, series_row, additional=(), kind='commercial'):
        learner = types.SimpleNamespace(pk=7, email='a@example.invalid',
                                        training_plan=[{'moduleId': 'STALE'}])
        profile = types.SimpleNamespace(id=248, enrolment_id=7)
        model = types.SimpleNamespace(all_learners=types.SimpleNamespace(
            filter=lambda **kwargs: types.SimpleNamespace(first=lambda: learner)))
        detail = types.ModuleType('learner_api.learner_detail'); detail.SOURCE_MODELS = {kind: model}
        identity = types.ModuleType('learner_api.identity')
        identity.learner_profile_for_source = Mock(return_value=profile)
        learning_plan = types.ModuleType('learner_api.learning_plan')
        learning_plan.install_canonical_training_plan_module_ids = Mock(side_effect=lambda source, owner: (
            setattr(source, '_canonical_training_plan', [{'moduleId': module_id} for module_id in assigned])
            or source._canonical_training_plan
        ))
        lectures = types.ModuleType('learner_api.attendance_lectures')
        lectures.read_assigned_modules = lambda source: [
            {'id': entry['moduleId']} for entry in source._canonical_training_plan
        ]
        lectures.shared_teams_sources = Mock(return_value=shared)
        self.ns['read'].side_effect = lambda sql, params=(): (
            [{'module_catalogue_id': module_id} for module_id in additional]
            if "c.settings_json->>'extraTeamsLiveSessionId'=%s" in sql
            else [series_row] if series_row else [])
        with patch.dict(sys.modules, {
                'learner_api.learner_detail': detail,
                'learner_api.identity': identity,
                'learner_api.learning_plan': learning_plan,
                'learner_api.attendance_lectures': lectures,
        }):
            return self.ns['learner_series'](kind, 7, 'S'), lectures.shared_teams_sources

    def test_learner_series_uses_canonical_plan_not_stale_enrolment_json(self):
        series = {'id': 'S', 'module_catalogue_id': 'CANONICAL', 'status': 'active'}

        (learner, found), _shared = self.learner_series(['CANONICAL'], {}, series)

        self.assertIsNotNone(learner)
        self.assertIs(found, series)
        self.assertEqual(learner.training_plan, [{'moduleId': 'STALE'}])
        self.assertEqual(learner._canonical_training_plan, [{'moduleId': 'CANONICAL'}])

    def test_learner_series_fails_closed_without_canonical_owner(self):
        learner = types.SimpleNamespace(pk=7, email='a@example.invalid')
        model = types.SimpleNamespace(all_learners=types.SimpleNamespace(
            filter=lambda **kwargs: types.SimpleNamespace(first=lambda: learner)))
        detail = types.ModuleType('learner_api.learner_detail'); detail.SOURCE_MODELS = {'commercial': model}
        identity = types.ModuleType('learner_api.identity')
        identity.learner_profile_for_source = Mock(return_value=None)
        learning_plan = types.ModuleType('learner_api.learning_plan')
        learning_plan.install_canonical_training_plan_module_ids = Mock()
        lectures = types.ModuleType('learner_api.attendance_lectures')
        lectures.read_assigned_modules = Mock()
        lectures.shared_teams_sources = Mock()

        with patch.dict(sys.modules, {
                'learner_api.learner_detail': detail,
                'learner_api.identity': identity,
                'learner_api.learning_plan': learning_plan,
                'learner_api.attendance_lectures': lectures,
        }):
            result = self.ns['learner_series']('commercial', 7, 'S')

        self.assertEqual(result, (None, None))
        identity.learner_profile_for_source.assert_called_once_with(
            learner, 7, heal=False, fields=('id', 'enrolment_id'),
        )
        learning_plan.install_canonical_training_plan_module_ids.assert_not_called()
        lectures.read_assigned_modules.assert_not_called()
        self.ns['read'].assert_not_called()

    def test_learner_series_accepts_a_learner_on_a_shared_teams_duplicate(self):
        series = {'id': 'S', 'module_catalogue_id': 'SOURCE', 'status': 'Active'}
        (learner, found), shared = self.learner_series(['ALIAS', 'OTHER'], {'ALIAS': {'SOURCE'}}, series)
        self.assertIsNotNone(learner)
        self.assertEqual(found, {**series, 'learner_shared_module_ids': ['ALIAS']})
        self.assertEqual(set(shared.call_args.args[0]), {'ALIAS', 'OTHER'})
        self.assertIn("lower(btrim(s.status)) NOT IN ('deleted','superseded','failed')", self.ns['read'].call_args.args[0])

    def test_learner_series_current_join_uses_canonical_module_visibility(self):
        series = {'id': 'S', 'module_catalogue_id': 'SOURCE', 'status': 'active'}
        self.learner_series(['SOURCE'], {}, series)
        sql = self.ns['read'].call_args.args[0]
        self.assertIn(current_status_sql('m'), sql)
        self.assertNotIn('m.deleted_at', sql)
        self.assertNotIn('m.is_programme_deleted', sql)

    def test_learner_series_saved_results_preserve_inactive_parent_history(self):
        series = {'id': 'S', 'module_catalogue_id': 'SOURCE', 'status': 'active'}
        learner = types.SimpleNamespace(pk=7, email='a@example.invalid')
        profile = types.SimpleNamespace(id=248, enrolment_id=7)
        model = types.SimpleNamespace(all_learners=types.SimpleNamespace(
            filter=lambda **kwargs: types.SimpleNamespace(first=lambda: learner)))
        detail = types.ModuleType('learner_api.learner_detail'); detail.SOURCE_MODELS = {'commercial': model}
        identity = types.ModuleType('learner_api.identity')
        identity.learner_profile_for_source = Mock(return_value=profile)
        learning_plan = types.ModuleType('learner_api.learning_plan')
        learning_plan.install_canonical_training_plan_module_ids = Mock(side_effect=lambda source, owner: (
            setattr(source, '_canonical_training_plan', [{'moduleId': 'SOURCE'}])
            or source._canonical_training_plan
        ))
        lectures = types.ModuleType('learner_api.attendance_lectures')
        lectures.read_assigned_modules = lambda source: [
            {'id': entry['moduleId']} for entry in source._canonical_training_plan
        ]
        lectures.shared_teams_sources = Mock(return_value={})
        self.ns['read'].return_value = [series]
        with patch.dict(sys.modules, {
                'learner_api.learner_detail': detail,
                'learner_api.identity': identity,
                'learner_api.learning_plan': learning_plan,
                'learner_api.attendance_lectures': lectures,
        }):
            found_learner, found_series = self.ns['learner_series'](
                'commercial', 7, 'S', linked_recordings=True)
        self.assertIs(found_learner, learner)
        self.assertIs(found_series, series)
        sql = self.ns['read'].call_args.args[0]
        self.assertNotIn(current_status_sql('m'), sql)
        self.assertNotIn('m.deleted_at', sql)
        self.assertNotIn('m.is_programme_deleted', sql)

    def test_learner_series_rejects_unassigned_and_keeps_direct_assignments_unchanged(self):
        series = {'id': 'S', 'module_catalogue_id': 'SOURCE', 'status': 'active'}
        self.assertEqual(self.learner_series(['OTHER'], {'OTHER': {'ELSEWHERE'}}, series)[0], (None, None))
        (_, found), shared = self.learner_series(['SOURCE'], {}, series)
        self.assertIs(found, series)
        shared.assert_not_called()
        self.assertEqual(self.learner_series(['SOURCE'], {}, None)[0], (None, None))

    def test_booked_shared_additional_meeting_is_limited_to_its_single_session(self):
        series = {'id': 'S', 'module_catalogue_id': 'SOURCE', 'status': 'week-meeting',
                  'meeting_type': 'week-additional', 'join_url': 'https://teams.example/masterclass'}
        for kind in ('commercial', 'apprenticeship'):
            with self.subTest(kind=kind):
                (learner, found), _ = self.learner_series(['ALIAS'], {}, series, additional=['ALIAS'], kind=kind)
                self.assertIsNotNone(learner)
                self.assertEqual(found, {**series, 'learner_shared_module_ids': ['ALIAS'],
                                       'linked_session_numbers': {1}, 'additional_meeting_access': True})
                sql = self.ns['read'].call_args.args[0]
                self.assertIn(visible_child_sql('c'), sql)
                self.assertIn(current_status_sql('m'), sql)
                self.assertIn(visible_week_sql('w'), sql)
                for column in ('deleted_at', 'is_programme_deleted', 'deleted_via_parent'):
                    self.assertNotIn(column, sql)
        self.assertEqual(self.learner_series(['OTHER'], {}, series)[0], (None, None))
        regular = {**series, 'status': 'active', 'meeting_type': 'linked-external'}
        self.assertEqual(self.learner_series(['ALIAS'], {}, regular, additional=['ALIAS'])[0], (None, None))

    def test_booked_additional_results_keep_only_the_learners_own_attendance(self):
        learner = types.SimpleNamespace(email=' A@EXAMPLE.invalid ')
        series = {'id': 'S', 'learner_shared_module_ids': ['ALIAS'],
                  'linked_session_numbers': {1}, 'additional_meeting_access': True}
        self.ns['learner_series'] = Mock(return_value=(learner, series))
        self.ns['result_rows'] = Mock(return_value=[{'attendance': [{'email': 'a@example.invalid'}]}])
        recorded = types.ModuleType('learner_api.recorded_attendance')
        recorded.saved_delivery_mode = Mock(return_value='live')
        recorded.apply_recorded_attendance = Mock()
        rules = types.ModuleType('learner_api.attendance_rules'); rules.attendance_outcome = Mock()
        with patch.dict(sys.modules, {'learner_api.recorded_attendance': recorded, 'learner_api.attendance_rules': rules}):
            response = self.ns['learner_results'](self.req('learner'), kind='commercial', learner_id=7, series_id='S', session_number=1)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['sessions'][0]['attendance'], [{'email': 'a@example.invalid'}])
        self.ns['result_rows'].assert_called_once_with(series, session_number=1, email='a@example.invalid')
        self.ns['result_rows'].reset_mock()
        response = self.ns['learner_results'](self.req('learner'), kind='commercial', learner_id=7, series_id='S', session_number=2)
        self.assertEqual(response.status_code, 404)
        self.ns['result_rows'].assert_not_called()

    def test_recorded_learner_session_details_preserve_pre_conversion_live_absence(self):
        learner = types.SimpleNamespace(id=7, email='a@example.invalid')
        self.ns['learner_series'] = Mock(return_value=(learner, {'id': 'S'}))
        before = {'id': 'BEFORE', 'startsAt': '2026-10-06T08:00:00Z', 'endsAt': '2026-10-06T10:00:00Z',
                  'attendance': [{'status': 'absent', 'rawStatus': 'absent'}]}
        after = {**before, 'id': 'AFTER', 'startsAt': '2026-10-13T08:00:00Z', 'endsAt': '2026-10-13T10:00:00Z'}
        self.ns['result_rows'] = Mock(return_value=[copy.deepcopy(before), copy.deepcopy(after)])
        history = types.ModuleType('learner_api.live_attendance_reporting')
        timeline = ('live', [(datetime(2026, 10, 7, tzinfo=timezone.utc), 'lazy')])
        history.delivery_timeline = Mock(return_value=timeline)
        pure = {'datetime': datetime, 'time': time, 'utc': timezone,
                'timezone': types.SimpleNamespace(is_naive=lambda value: value.tzinfo is None)}
        functions(ROOT.parent / 'learner_api/live_attendance_reporting.py', {'delivery_mode_for_session'}, pure)
        history.delivery_mode_for_session = pure['delivery_mode_for_session']
        recorded = types.ModuleType('learner_api.recorded_attendance')
        recorded.saved_delivery_mode = Mock(return_value='lazy')
        recorded.apply_recorded_attendance = Mock(side_effect=lambda rows, *_args, **_kwargs:
            [{**rows[0], 'attendance_basis': 'awaiting_recording'}])
        rules = types.ModuleType('learner_api.attendance_rules')
        rules.attendance_outcome = Mock(return_value=('absent', True))
        with patch.dict(sys.modules, {'learner_api.recorded_attendance': recorded,
                                     'learner_api.live_attendance_reporting': history,
                                     'learner_api.attendance_rules': rules}):
            response = self.ns['learner_results'](self.req('learner'), kind='commercial', learner_id=7,
                                                   series_id='S', session_number=1)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['sessions'][0], {**before, 'attendanceMode': 'live'})
        self.assertEqual(response['sessions'][1]['attendanceMode'], 'lazy')
        self.assertEqual(response['sessions'][1]['learningOutcome'], 'awaiting_recording')
        history.delivery_timeline.assert_called_once_with(7)
        recorded.apply_recorded_attendance.assert_called_once()
        self.assertEqual(recorded.apply_recorded_attendance.call_args.args[0][0]['session_id'], 'AFTER')

    def test_booked_additional_join_cannot_open_a_different_session(self):
        self.ns['learner_series'] = Mock(return_value=(object(), {
            'id': 'S', 'linked_session_numbers': {1}, 'additional_meeting_access': True}))
        self.ns['read'].reset_mock()
        response = self.ns['learner_join'](self.req('learner'), kind='commercial', learner_id=7, series_id='S', session_number=2)
        self.assertJoinError(response, 'not-found')
        self.ns['read'].assert_not_called()

    def test_booked_additional_join_keeps_the_verified_oneoff_link(self):
        response = self.join(series={'linked_session_numbers': {1}, 'additional_meeting_access': True},
                             occurrence={'join_url': 'https://teams.microsoft.com/meet/masterclass'})
        self.assertEqual(response['location'], 'https://teams.microsoft.com/meet/masterclass')
        self.assertIn('live_session_join_launches', self.cursor.execute.call_args.args[0])

    def test_booked_additional_content_does_not_grant_another_sessions_artifact(self):
        access = types.ModuleType('curriculum_api.linked_recording_access')
        access.linked_artifact_allowed = Mock(return_value=False)
        series = {'id': 'S', 'linked_session_numbers': {1}, 'additional_meeting_access': True}
        self.ns['learner_series'] = Mock(return_value=(object(), series))
        self.ns['stored_content'] = Mock(return_value=Response({'url': 'https://storage.invalid/recording'}))
        with patch.dict(sys.modules, {'curriculum_api.linked_recording_access': access}):
            self.assertEqual(self.ns['learner_content'](self.req('learner'), kind='commercial', learner_id=7,
                                                      series_id='S', artifact_id='OTHER').status_code, 404)
            self.ns['stored_content'].assert_not_called()
            access.linked_artifact_allowed.return_value = True
            self.assertEqual(self.ns['learner_content'](self.req('learner'), kind='commercial', learner_id=7,
                                                      series_id='S', artifact_id='OWN').status_code, 200)
            self.ns['stored_content'].assert_called_once()

    def test_linked_recording_grants_only_the_linked_sessions_and_never_join(self):
        access = types.ModuleType('curriculum_api.linked_recording_access')
        access.linked_session_numbers = Mock(return_value={3})
        series = {'id': 'S', 'module_catalogue_id': 'MOD-B', 'status': 'active'}
        self.ns['__package__'] = 'curriculum_api'
        try:
            with patch.dict(sys.modules, {'curriculum_api.linked_recording_access': access}):
                # Join and every other caller keep the old rule: not assigned, not shared -> refused.
                self.assertEqual(self.learner_series(['MOD-A'], {}, series)[0], (None, None))
                access.linked_session_numbers.assert_not_called()
                learner = types.SimpleNamespace(email='a@example.invalid')
                learner.pk = 7
                profile = types.SimpleNamespace(id=248, enrolment_id=7)
                model = types.SimpleNamespace(all_learners=types.SimpleNamespace(
                    filter=lambda **kwargs: types.SimpleNamespace(first=lambda: learner)))
                detail = types.ModuleType('learner_api.learner_detail'); detail.SOURCE_MODELS = {'commercial': model}
                identity = types.ModuleType('learner_api.identity')
                identity.learner_profile_for_source = Mock(return_value=profile)
                learning_plan = types.ModuleType('learner_api.learning_plan')
                learning_plan.install_canonical_training_plan_module_ids = Mock(side_effect=lambda source, owner: (
                    setattr(source, '_canonical_training_plan', [{'moduleId': 'MOD-A'}])
                    or source._canonical_training_plan
                ))
                lectures = types.ModuleType('learner_api.attendance_lectures')
                lectures.read_assigned_modules = lambda source: [
                    {'id': entry['moduleId']} for entry in source._canonical_training_plan
                ]
                lectures.shared_teams_sources = Mock(return_value={})
                self.ns['read'].return_value = [series]
                with patch.dict(sys.modules, {
                        'learner_api.learner_detail': detail,
                        'learner_api.identity': identity,
                        'learner_api.learning_plan': learning_plan,
                        'learner_api.attendance_lectures': lectures,
                }):
                    _, found = self.ns['learner_series']('commercial', 7, 'S', linked_recordings=True)
                self.assertEqual(found, {**series, 'linked_session_numbers': {3}})
                self.assertEqual(access.linked_session_numbers.call_args.args, ({'MOD-A'}, 'S'))
        finally:
            self.ns.pop('__package__', None)
        self.ns['learner_series'] = Mock(return_value=(learner, found))
        response = self.ns['learner_results'](self.req('learner'), kind='commercial', learner_id=7, series_id='S', session_number=2)
        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.ns['learner_series'].call_args.kwargs, {'linked_recordings': True})
        # The linked session itself: served, but never projected as the
        # learner's own recorded attendance, even for a recorded-delivery learner.
        recorded = types.ModuleType('learner_api.recorded_attendance')
        recorded.saved_delivery_mode = Mock(return_value='lazy')
        recorded.apply_recorded_attendance = Mock()
        rules = types.ModuleType('learner_api.attendance_rules'); rules.attendance_outcome = Mock()
        self.ns['result_rows'] = Mock(return_value=[{'id': 'OCC-3', 'attendance': [{'email': 'a@example.invalid', 'status': 'absent'}], 'artifacts': []}])
        with patch.dict(sys.modules, {'learner_api.recorded_attendance': recorded, 'learner_api.attendance_rules': rules}):
            response = self.ns['learner_results'](self.req('learner'), kind='commercial', learner_id=7, series_id='S', session_number=3)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content['sessions'][0]['attendanceMode'], 'live')
        self.assertEqual(response.content['sessions'][0]['attendance'], [])
        recorded.saved_delivery_mode.assert_not_called()
        recorded.apply_recorded_attendance.assert_not_called()

    def test_reported_catchup_is_shown_without_changing_original_absence(self):
        self.ns['read'].return_value = [{
            'occurrence_id': 'O', 'learner_email': 'a@example.invalid',
            'recovery_status': 'catchup_booked',
            'recovery_method': 'catch-up', 'recovery_reference': 'catch-up:7:1',
        }]
        rows = [{'id': 'O', 'attendance': session_roster(['a@example.invalid'], [], complete=True)}]

        self.ns['apply_recovery'](rows)

        person = rows[0]['attendance'][0]
        self.assertEqual(person['status'], 'absent')
        self.assertEqual(person['attendance'], 0)
        self.assertEqual(person['finalOutcome'], 'absent')
        self.assertEqual(person['effectiveAttendance'], 0)
        self.assertTrue(person['absenceReported'])
        self.assertEqual(person['recoveryStatus'], 'catchup_booked')
        self.assertEqual(person['recoveryType'], 'catch-up')
        self.assertFalse(person['excused'])

    def test_absent_without_report_is_shown_as_no_recovery(self):
        self.ns['read'].return_value = []
        rows = [{'id': 'O', 'attendance': session_roster(['a@example.invalid'], [], complete=True)}]

        self.ns['apply_recovery'](rows)

        person = rows[0]['attendance'][0]
        self.assertFalse(person['absenceReported'])
        self.assertEqual(person['recoveryStatus'], 'none')
        self.assertEqual(person['recoveryType'], 'none')
        self.assertEqual(person['finalOutcome'], 'absent')

    def test_completed_catchup_is_made_up_without_rewriting_original_absence(self):
        self.ns['read'].return_value = [{
            'occurrence_id': 'O', 'learner_email': 'a@example.invalid',
            'recovery_status': 'completed',
            'recovery_method': 'catch-up', 'recovery_reference': 'catch-up:7:1',
        }]
        rows = [{'id': 'O', 'attendance': session_roster(['a@example.invalid'], [], complete=True)}]

        self.ns['apply_recovery'](rows)

        person = rows[0]['attendance'][0]
        self.assertEqual(person['status'], 'absent')
        self.assertEqual(person['attendance'], 0)
        self.assertEqual(person['rawStatus'], 'absent')
        self.assertEqual(person['recoveryStatus'], 'completed')
        self.assertTrue(person['catchupCompleted'])
        self.assertTrue(person['excused'])
        self.assertEqual(person['effectiveStatus'], 'made_up')
        self.assertEqual(person['effectiveAttendance'], 1)
        self.assertEqual(person['finalOutcome'], 'made_up')

    def _alternative_recovery(self, register):
        self.ns['read'].side_effect = [[{
            'occurrence_id': 'O', 'learner_email': 'a@example.invalid',
            'recovery_status': 'requested',
            'recovery_method': 'alternative', 'recovery_reference': 'alternative:ALT',
        }], register]
        rows = [{'id': 'O', 'attendance': session_roster(['a@example.invalid'], [], complete=True)}]
        self.ns['apply_recovery'](rows)
        return rows[0]['attendance'][0]

    def test_attended_alternative_session_is_made_up_without_rewriting_original_absence(self):
        person = self._alternative_recovery([{'occurrence_id': 'ALT', 'learner_email': 'a@example.invalid'}])
        query, params = self.ns['read'].call_args.args
        self.assertIn("attendance_status='present'", query)
        self.assertEqual(params, [['ALT'], ['a@example.invalid']])
        self.assertEqual((person['rawStatus'], person['attendance']), ('absent', 0))
        self.assertEqual((person['recoveryStatus'], person['recoveryType']), ('completed', 'alternative'))
        self.assertEqual((person['effectiveStatus'], person['effectiveAttendance'], person['finalOutcome']),
                         ('made_up', 1, 'made_up'))

    def test_unattended_alternative_session_stays_absent(self):
        person = self._alternative_recovery([])
        self.assertEqual((person['recoveryStatus'], person['finalOutcome'], person['effectiveAttendance']),
                         ('requested', 'absent', 0))

    def test_recovery_report_never_changes_present_attendance(self):
        self.ns['read'].return_value = [{
            'occurrence_id': 'O', 'learner_email': 'a@example.invalid',
            'recovery_status': 'requested',
            'recovery_method': 'recorded', 'recovery_reference': '',
        }]
        rows = [{'id': 'O', 'attendance': session_roster(
            ['a@example.invalid'], [{'email': 'a@example.invalid', 'total_attendance_seconds': 181}], complete=True,
        )}]

        self.ns['apply_recovery'](rows)

        person = rows[0]['attendance'][0]
        self.assertEqual(person['status'], 'present')
        self.assertFalse(person['absenceReported'])
        self.assertEqual(person['recoveryStatus'], 'none')


class ArchiveWorkerTests(unittest.TestCase):
    def setUp(self):
        network = patch('socket.socket', side_effect=AssertionError('Network forbidden'))
        network.start(); self.addCleanup(network.stop)
        self.transport = types.ModuleType('coach_api.views')
        self.transport.get_graph_settings = lambda: {'base_url': 'https://graph.microsoft.com/v1.0'}
        self.transport.microsoft_graph_token = Mock(return_value='synthetic-token')
        self.transport.microsoft_graph_request = Mock()
        self.storage = types.ModuleType('learner_api.evidence_storage')
        self.storage.upload_blob = Mock()
        self.response_error = type('ServiceResponseError', (Exception,), {})
        self.request_error = type('ServiceRequestError', (Exception,), {})
        self.http_error = type('HttpResponseError', (Exception,), {})
        self.views = types.ModuleType('curriculum_api.views')
        self.views.teams_online_meeting_owner_id = lambda *args: 'owner'
        modules = patch.dict(sys.modules, {'coach_api.views': self.transport, 'coach_api.shared.infrastructure.graph_client': self.transport,
            'learner_api.evidence_storage': self.storage, 'curriculum_api.views': self.views})
        modules.start(); self.addCleanup(modules.stop)

    def archive(self, *, state=None, exists=True, failure=False, kind='recording', timed=False, headers=None,
                artifact_ids=None, download_fail_once=False, http_status=None, range_responses=None,
                saved_occurrence_id='O', cloud_error=None, azure_size=15):
        blob = Mock(); blob.exists.return_value = exists
        blob.get_blob_properties.return_value.size = azure_size
        blob.download_blob.return_value.readall.return_value = b'WEBVTT\n\n00:00:01.000 --> 00:00:03.000\n<v Speaker>Hello</v>'
        client = Mock(); client.get_blob_client.return_value = blob
        response = Mock()
        response.iter_bytes.return_value = ([b'WEBVTT\n\n1\n00:01 --> 00:03\n<v Speaker>Hello</v>']
            if kind == 'transcript' else [b'synthetic-', b'movie'])
        if failure:
            response.raise_for_status.side_effect = RuntimeError('synthetic private error')
        if http_status:
            request = httpx.Request('GET', 'https://graph.invalid/private')
            failure_response = httpx.Response(http_status, request=request)
            response.raise_for_status.side_effect = httpx.HTTPStatusError(
                'synthetic private response', request=request, response=failure_response)
        if download_fail_once:
            calls = 0
            def chunks(_size):
                nonlocal calls
                calls += 1
                if calls == 1:
                    yield b'partial-'
                    raise httpx.ReadTimeout('synthetic interruption')
                yield b'synthetic-'
                yield b'movie'
            response.iter_bytes.side_effect = chunks
        http = Mock()
        self.http = http
        def graph_content(_method, _url, *, headers):
            if kind == 'transcript' and headers.get('Accept') != 'text/vtt':
                raise RuntimeError('Graph requires a supported transcript content format')
            if range_responses is not None:
                return nullcontext(range_responses.pop(0))
            return nullcontext(response)
        response.headers = headers or {}
        http.stream.side_effect = graph_content
        self.ns = {'__name__': 'curriculum_api.session_archive', '__package__': 'curriculum_api',
            'read': Mock(side_effect=[[{'id': 'S', 'module_catalogue_id': 'M', 'module_title': 'Calculus',
                'organizer_email': 'owner@example.invalid', 'online_meeting_id': 'meeting', 'join_url': 'https://teams.microsoft.com/meet/example'}],
                [{'group_id': 'G', 'group_name': 'Group'}], [{'id': 'O', 'session_number': 1}],
                [{'id': 'A', 'occurrence_id': 'O', 'artifact_type': kind, 'graph_artifact_id': 'GRA', 'saved_status': state,
                  'saved_occurrence_id': saved_occurrence_id,
                  'saved_name': 'existing/module/session/recording.mp4' if exists else None}]]),
            'storage_client': lambda: client, 'CONTAINER': 'session-recordings', 'archive_prefix': archive_prefix,
            'transcript_text': transcript_text, 'transcript_timing_ready': lambda artifact: timed,
            'artifact_metadata': artifact_metadata, 'active_artifacts': active_artifacts,
            'save_transcript_timing': Mock(), 'TransferProgress': Mock(), 'byte_count': byte_count,
            'save_archive': Mock(), 'tempfile': tempfile, 'sleep': Mock(),
            'copy_matched_recording': Mock(return_value=False),
            'verify_existing_recording': Mock(return_value=True),
            'os': os, 're': re, 'DOWNLOAD_RANGE_BYTES': 16 * 1024 * 1024,
            'httpx': types.SimpleNamespace(Client=lambda **kwargs: nullcontext(http),
                                           HTTPError=httpx.HTTPError, RequestError=httpx.RequestError,
                                           ReadError=httpx.ReadError),
            'quote': __import__('urllib.parse', fromlist=['quote']).quote,
            'ResourceExistsError': type('ResourceExistsError', (Exception,), {}),
            'ServiceResponseError': self.response_error, 'ServiceRequestError': self.request_error,
            'HttpResponseError': self.http_error,
            'result_rows': lambda series: [], 'log': Mock(),
            # No other row holds a saved copy of the same Teams file in these scenarios.
            'saved_copy_of_same_recording': lambda artifact: None}
        reporter = self.ns['TransferProgress'].return_value
        reporter.update.side_effect = lambda phase, *args, **kwargs: setattr(reporter, 'phase', phase)
        if cloud_error:
            self.ns['copy_matched_recording'].side_effect = cloud_error
        functions(ROOT / 'session_archive.py', {'ArchiveResult', 'archive_series'}, self.ns)
        return self.ns['archive_series']('S', lease_id='owned-lease', artifact_ids=artifact_ids), blob

    def test_targeted_recovery_skips_other_artifacts_and_attendance_exports(self):
        errors, blob = self.archive(exists=False, artifact_ids=['OTHER'])
        self.assertEqual(errors, [])
        blob.exists.assert_not_called()
        self.storage.upload_blob.assert_not_called()
        self.ns['save_archive'].assert_not_called()

    def attendance_archive(self, *, failure=None, original_failure=False, malformed=False):
        self.archive(state='ready')
        client = Mock()
        csv_blob, original_blob = Mock(), Mock()
        client.get_blob_client.side_effect = [csv_blob, original_blob]
        if failure:
            (original_blob if original_failure else csv_blob).upload_blob.side_effect = failure
        self.ns.update(storage_client=lambda: client, json=json, attendance_csv=attendance_csv,
                       result_rows=lambda series: [{'id': 'O', 'reportReady': True, 'sessionNumber': 1,
                           'attendance': [{'name': 'Learner', 'email': 'learner@example.invalid', **({} if malformed else {'seconds': 200})}]}])
        self.ns['read'].side_effect = [[{'id': 'S', 'module_catalogue_id': 'M'}],
                                      [{'group_id': 'G'}], [{'id': 'O', 'session_number': 1}], [],
                                      [{'raw_data': {'duration': 200}}]]
        return self.ns['archive_series']('S'), csv_blob, original_blob

    def test_attendance_archives_keep_the_csv_and_original_teams_evidence(self):
        errors, csv_blob, original_blob = self.attendance_archive()
        self.assertEqual(errors, [])
        self.assertIn(b'learner@example.invalid', csv_blob.upload_blob.call_args.args[0])
        self.assertEqual(json.loads(original_blob.upload_blob.call_args.args[0]), [{'raw_data': {'duration': 200}}])
        self.assertEqual(csv_blob.upload_blob.call_args.kwargs, {'overwrite': True})
        self.assertEqual(original_blob.upload_blob.call_args.kwargs, {'overwrite': True})

    def test_attendance_failure_reports_the_storage_stage_without_private_error_text(self):
        for original in (False, True):
            with self.subTest(original=original):
                failure = self.http_error('private credentials https://private.invalid?token=secret')
                failure.status_code = 403
                errors, csv_blob, original_blob = self.attendance_archive(failure=failure, original_failure=original)
                phase = 'uploading_original' if original else 'uploading_csv'
                self.assertIn(f'during {phase} (HttpResponseError, HTTP 403)', errors[0])
                self.assertNotIn('private', errors[0])
                self.assertNotIn('token', str(self.ns['log'].warning.call_args))
                if not original:
                    original_blob.upload_blob.assert_not_called()

    def test_attendance_export_failure_is_not_misreported_as_an_upload_failure(self):
        errors, csv_blob, original_blob = self.attendance_archive(malformed=True)
        self.assertIn('during exporting (KeyError)', errors[0])
        csv_blob.upload_blob.assert_not_called()
        original_blob.upload_blob.assert_not_called()

    def test_ready_recording_does_not_redownload_or_reupload(self):
        errors, blob = self.archive(state='ready')
        self.assertEqual(errors, [])
        self.transport.microsoft_graph_token.assert_not_called()
        self.storage.upload_blob.assert_not_called(); blob.exists.assert_not_called()

    def test_archive_derives_group_name_through_the_canonical_group_fk(self):
        self.archive(state='ready')
        sql, params = self.ns['read'].call_args_list[1].args
        self.assertIn('LEFT JOIN curriculum.groups g ON g.group_id=m.group_id', sql)
        self.assertIn('SELECT m.group_id,g.group_name', sql)
        self.assertNotIn('SELECT group_id,group_name FROM curriculum.modules', sql)
        self.assertEqual(params, ['M'])

    def test_existing_transcript_backfills_timings_without_graph_or_any_reupload(self):
        errors, blob = self.archive(state='ready', kind='transcript')
        self.assertEqual(errors, [])
        self.ns['save_transcript_timing'].assert_called_once()
        self.transport.microsoft_graph_token.assert_not_called()
        self.storage.upload_blob.assert_not_called()
        blob.upload_blob.assert_not_called()
        errors, blob = self.archive(state='ready', kind='transcript', timed=True)
        self.assertEqual(errors, [])
        blob.download_blob.assert_not_called()
        self.ns['save_transcript_timing'].assert_not_called()

    def test_uploaded_file_after_crash_is_reused_at_original_path(self):
        errors, _ = self.archive()
        self.assertEqual(errors, [])
        self.transport.microsoft_graph_token.assert_called_once()
        self.ns['verify_existing_recording'].assert_called_once()
        self.storage.upload_blob.assert_not_called()
        self.assertEqual(self.ns['save_archive'].call_args.args[1], 'existing/module/session/recording.mp4')

    def test_incomplete_existing_blob_uses_a_new_path_and_is_never_overwritten(self):
        errors, blob = self.archive(state='failed')
        # Re-run with the first blob mismatched and a fresh repair path.
        self.ns['read'].side_effect = [
            [{'id': 'S', 'module_catalogue_id': 'M', 'module_title': 'Calculus',
              'organizer_email': 'owner@example.invalid', 'online_meeting_id': 'meeting',
              'join_url': 'https://teams.microsoft.com/meet/example'}],
            [{'group_id': 'G', 'group_name': 'Group'}], [{'id': 'O', 'session_number': 1}],
            [{'id': 'A', 'occurrence_id': 'O', 'artifact_type': 'recording',
              'graph_artifact_id': 'GRA', 'saved_status': 'failed', 'saved_occurrence_id': 'O',
              'saved_name': 'existing/module/session/recording.mp4'}],
        ]
        blob.exists.side_effect = [True, False]
        self.ns['verify_existing_recording'].return_value = False
        self.storage.upload_blob.reset_mock()
        self.ns['save_archive'].reset_mock()
        self.assertEqual(self.ns['archive_series']('S', lease_id='owned-lease', artifact_ids=['A']), [])
        self.assertTrue(any(call.args[1].endswith('recording-repair-1.mp4')
                            for call in self.ns['save_archive'].call_args_list))
        self.assertTrue(all(call.kwargs.get('overwrite') is False
                            for call in self.storage.upload_blob.call_args_list))

    def test_failed_recording_moved_to_correct_session_gets_new_archive_path(self):
        errors, _ = self.archive(state='failed', exists=False, saved_occurrence_id='OTHER')
        self.assertEqual(errors, [])
        self.assertNotEqual(self.ns['save_archive'].call_args.args[1],
                            'existing/module/session/recording.mp4')
        self.assertTrue(self.ns['save_archive'].call_args.args[1].endswith('/recording-A.mp4'))

    def test_recording_streams_to_bounded_upload_without_overwrite(self):
        captured = []
        self.storage.upload_blob.side_effect = lambda stream, *args, **kwargs: captured.append((stream.read(), args, kwargs))
        errors, _ = self.archive(exists=False)
        self.assertEqual(errors, [])
        self.assertEqual(captured[0][0], b'synthetic-movie')
        self.assertEqual(captured[0][1][0], 'session-recordings')
        self.assertEqual(captured[0][2], {'overwrite': False, 'upload_block_bytes': 1048576, 'max_concurrency': 8,
            'retry_total': 2, 'read_timeout': 45,
            'progress_hook': self.ns['TransferProgress'].return_value.uploaded})

    def test_verified_onedrive_copy_skips_local_transfer(self):
        errors, _ = self.archive(exists=False)
        self.assertEqual(errors, [])
        self.ns['copy_matched_recording'].assert_called_once()
        # A separate run with a verified cloud copy must never fetch/upload
        # the same MP4 through this worker's temporary file.
        original = self.ns['copy_matched_recording']
        original.return_value = True
        self.ns['read'].side_effect = [
            [{'id': 'S', 'module_catalogue_id': 'M', 'module_title': 'Calculus',
              'organizer_email': 'owner@example.invalid', 'online_meeting_id': 'meeting',
              'join_url': 'https://teams.microsoft.com/meet/example'}],
            [{'group_id': 'G', 'group_name': 'Group'}], [{'id': 'O', 'session_number': 1}],
            [{'id': 'A', 'occurrence_id': 'O', 'artifact_type': 'recording',
              'graph_artifact_id': 'GRA', 'saved_status': None, 'saved_occurrence_id': 'O',
              'saved_name': None}],
        ]
        self.ns['storage_client']().get_blob_client.return_value.exists.return_value = False
        self.http.stream.reset_mock()
        self.storage.upload_blob.reset_mock()
        self.assertEqual(self.ns['archive_series']('S', lease_id='owned-lease', artifact_ids=['A']), [])
        self.http.stream.assert_not_called()
        self.storage.upload_blob.assert_not_called()

    def test_onedrive_failure_falls_back_to_graph_download(self):
        errors, _ = self.archive(exists=False, cloud_error=RuntimeError('synthetic private URL'))
        self.assertEqual(errors, [])
        self.storage.upload_blob.assert_called_once()
        self.assertEqual(self.ns['save_archive'].call_args.kwargs.get('state', 'ready'), 'ready')
        self.assertNotIn('synthetic private URL', str(self.ns['log'].warning.call_args))

    def test_transient_azure_response_retries_without_downloading_recording_again(self):
        uploaded = []
        def upload(stream, *args, **kwargs):
            uploaded.append(stream.read())
            if len(uploaded) == 1:
                raise self.response_error('synthetic connection loss')
        self.storage.upload_blob.side_effect = upload
        errors, _ = self.archive(exists=False)
        self.assertEqual(errors, [])
        self.assertEqual(uploaded, [b'synthetic-movie', b'synthetic-movie'])
        self.assertEqual(self.ns['save_archive'].call_args.kwargs.get('state', 'ready'), 'ready')

    def test_interrupted_graph_stream_retries_from_empty_file(self):
        uploaded = []
        self.storage.upload_blob.side_effect = lambda stream, *args, **kwargs: uploaded.append(stream.read())
        errors, _ = self.archive(exists=False, download_fail_once=True)
        self.assertEqual(errors, [])
        self.assertEqual(self.http.stream.call_count, 2)
        self.assertEqual(uploaded, [b'synthetic-movie'])
        self.ns['sleep'].assert_called_once_with(1)

    def test_large_recording_downloads_validated_ranges_in_order(self):
        parts = []
        for span, content in [('bytes 0-4/10', b'abcde'), ('bytes 5-9/10', b'fghij')]:
            response = Mock(status_code=206, headers={'Content-Range': span})
            response.iter_bytes.return_value = [content]
            parts.append(response)
        uploaded = []
        self.storage.upload_blob.side_effect = lambda stream, *args, **kwargs: uploaded.append(stream.read())
        errors, _ = self.archive(exists=False, range_responses=parts, azure_size=10)
        self.assertEqual(errors, [])
        self.assertEqual(uploaded, [b'abcdefghij'])
        self.assertEqual([call.kwargs['headers']['Range'] for call in self.http.stream.call_args_list],
                         ['bytes=0-16777215', 'bytes=5-16777220'])

    def test_incomplete_range_retries_only_that_range(self):
        parts = []
        for span, content in [('bytes 0-4/10', b'abcde'), ('bytes 5-9/10', b'fg'),
                              ('bytes 5-9/10', b'fghij')]:
            response = Mock(status_code=206, headers={'Content-Range': span})
            response.iter_bytes.return_value = [content]
            parts.append(response)
        uploaded = []
        self.storage.upload_blob.side_effect = lambda stream, *args, **kwargs: uploaded.append(stream.read())
        errors, _ = self.archive(exists=False, range_responses=parts, azure_size=10)
        self.assertEqual(errors, [])
        self.assertEqual(uploaded, [b'abcdefghij'])
        self.assertEqual([call.kwargs['headers']['Range'] for call in self.http.stream.call_args_list],
                         ['bytes=0-16777215', 'bytes=5-16777220', 'bytes=5-16777220'])
        self.ns['sleep'].assert_called_once_with(1)

    def test_wrong_range_cannot_publish_a_truncated_video(self):
        response = Mock(status_code=206, headers={'Content-Range': 'bytes 1-5/10'})
        response.iter_bytes.return_value = [b'abcde']
        errors, _ = self.archive(exists=False, range_responses=[response])
        self.assertEqual(len(errors), 1)
        self.assertIn('ValueError', errors[0])
        self.storage.upload_blob.assert_not_called()

    def test_incomplete_azure_upload_is_not_marked_ready(self):
        errors, _ = self.archive(exists=False, azure_size=5)
        self.assertEqual(len(errors), 1)
        self.assertIn('ValueError', errors[0])
        self.assertEqual(self.ns['save_archive'].call_args.kwargs['state'], 'failed')

    def test_azure_connection_failure_retries_from_local_file(self):
        uploaded = []
        def upload(stream, *args, **kwargs):
            uploaded.append(stream.read())
            if len(uploaded) == 1:
                raise self.request_error('synthetic connection loss')
        self.storage.upload_blob.side_effect = upload
        errors, _ = self.archive(exists=False)
        self.assertEqual(errors, [])
        self.assertEqual(uploaded, [b'synthetic-movie', b'synthetic-movie'])
        self.assertEqual(self.http.stream.call_count, 1)

    def test_failed_archive_records_safe_phase_and_exception_type(self):
        errors, _ = self.archive(exists=False, failure=True)
        self.assertEqual(len(errors), 1)
        self.assertIn('during downloading (RuntimeError)', errors[0])
        self.assertNotIn('synthetic private error', errors[0])
        self.assertEqual(self.ns['save_archive'].call_args.kwargs['state'], 'failed')

    def test_graph_permission_denial_is_not_retried_and_keeps_only_status(self):
        errors, _ = self.archive(exists=False, http_status=403)
        self.assertEqual(self.http.stream.call_count, 1)
        self.assertIn('HTTP 403', errors[0])
        self.assertNotIn('synthetic private response', errors[0])
        self.storage.upload_blob.assert_not_called()

    def test_missing_recording_is_stored_as_a_not_found_diagnostic(self):
        from curriculum_api.meetings.domain.session_sync_issues import parse_sync_error
        errors, _ = self.archive(exists=False, http_status=404)

        self.assertEqual(self.http.stream.call_count, 1)
        self.assertIn('during downloading (HTTPStatusError, HTTP 404)', errors[0])
        self.assertNotIn('synthetic private response', errors[0])
        self.assertEqual(self.ns['save_archive'].call_args.kwargs['state'], 'failed')
        issue = parse_sync_error(errors[0])
        self.assertEqual((issue['category'], issue['fileType'], issue['httpStatus']), ('not_found', 'recording', 404))

    def test_reports_actual_download_bytes_then_upload_phase_without_invented_total(self):
        errors, _ = self.archive(exists=False)
        self.assertEqual(errors, [])
        reporter = self.ns['TransferProgress'].return_value
        reporter.update.assert_any_call('downloading', 15, None, force=True)
        reporter.update.assert_any_call('uploading', 0, 15)
        self.assertEqual(reporter.update.call_args.args, ('finalizing',))

    def test_known_download_size_and_encoded_response_do_not_share_a_false_percentage(self):
        for headers, total in [({'Content-Length': '15'}, 15),
                               ({'Content-Length': '10', 'Content-Encoding': 'gzip'}, None),
                               ({'Content-Length': 'invalid'}, None)]:
            with self.subTest(headers=headers):
                errors, _ = self.archive(exists=False, headers=headers)
                self.assertEqual(errors, [])
                self.ns['TransferProgress'].return_value.update.assert_any_call('downloading', 15, total, force=True)

    def test_archive_failure_is_visible_and_never_marked_ready(self):
        errors, _ = self.archive(exists=False, failure=True)
        self.assertEqual(len(errors), 1)
        self.assertNotIn('synthetic private error', errors[0])
        self.assertEqual(self.ns['save_archive'].call_args.kwargs['state'], 'failed')
        self.storage.upload_blob.assert_not_called()

    def test_transcript_requests_vtt_and_archives_readable_text(self):
        captured = []
        self.storage.upload_blob.side_effect = lambda stream, *args, **kwargs: captured.append((stream.read(), args))
        errors, blob = self.archive(exists=False, kind='transcript')
        self.assertEqual(errors, [])
        self.assertTrue(captured[0][0].startswith(b'WEBVTT'))
        self.assertEqual(captured[0][1][-1], 'text/vtt')
        self.assertEqual(self.ns['save_archive'].call_args.kwargs['text'], 'Speaker: Hello')
        blob.upload_blob.assert_called_once_with(b'Speaker: Hello', overwrite=True)

    def test_rejected_microsoft_transcript_stays_retryable_and_a_later_download_restores_text(self):
        errors, _ = self.archive(exists=False, kind='transcript', http_status=400)
        self.assertEqual(len(errors), 1)
        self.assertIn('HTTP 400', errors[0])
        self.assertEqual(self.ns['save_archive'].call_args.kwargs['state'], 'failed')
        self.storage.upload_blob.assert_not_called()
        self.assertNotIn('synthetic private response', errors[0])
        errors, _ = self.archive(state='failed', exists=False, kind='transcript')
        self.assertEqual(errors, [])
        self.assertEqual(self.ns['save_archive'].call_args.kwargs['text'], 'Speaker: Hello')
        self.assertNotIn('state', self.ns['save_archive'].call_args.kwargs)

    def worker(self, *, queued=True, partial=False):
        cursor = Mock(); cursor.__enter__ = Mock(return_value=cursor); cursor.__exit__ = Mock(return_value=False)
        cursor.fetchone.side_effect = [('S', True), None] if queued else [None]
        self.views.curriculum_teams_meeting_artifacts = Mock(return_value=Response(json.dumps({'errors': ['partial'] if partial else []}), 207 if partial else 200))
        ns = {'BaseCommand': object, 'CommandError': RuntimeError, 'json': json, 'uuid': uuid, 'logging': logging,
            're': re,
            'archive_runtime_preflight': Mock(return_value='synthetic:instance:1:s3'),
            'connections': {'default': types.SimpleNamespace(cursor=lambda: cursor)},
            'transaction': types.SimpleNamespace(atomic=nullcontext), 'archive_series': Mock(return_value=[]),
            'reconcile_component_links': Mock(return_value=0), 'invalidate_curriculum_cache': Mock(),
            'sync_post_lecture_feedback': Mock(),
            'sync_unmatched_attendance': Mock(),
            'RequestFactory': lambda: types.SimpleNamespace(post=lambda path: types.SimpleNamespace())}
        tree = ast.parse((ROOT / 'management/commands/process_session_results.py').read_text(encoding='utf-8'))
        node = next(n for n in tree.body if isinstance(n, ast.ClassDef))
        exec(compile(ast.Module(body=[node], type_ignores=[]), 'worker', 'exec'), ns)
        command = ns['Command'](); command.stdout = Mock()
        return command, ns, cursor

    def test_idle_worker_performs_no_external_calls(self):
        command, ns, _ = self.worker(queued=False)
        command.handle(limit=2, scheduled=False, provision_container=False)
        self.views.curriculum_teams_meeting_artifacts.assert_not_called()
        ns['archive_series'].assert_not_called()

    def test_worker_failure_logs_origin_and_lease_without_private_exception_text(self):
        command, ns, cursor = self.worker()
        self.views.curriculum_teams_meeting_artifacts.side_effect = RuntimeError('private-token@example.invalid')
        with self.assertLogs(level='INFO')as logs, self.assertRaisesRegex(RuntimeError,'Some session jobs need retry'):
            command.handle(limit=1,scheduled=False,provision_container=False)
        output='\n'.join(logs.output)
        self.assertIn('runtime=synthetic:instance:1:s3',output)
        self.assertIn('phase=graph_sync error_type=RuntimeError',output)
        self.assertIn('lease=',output)
        self.assertNotIn('private-token',output)
        finish=next(call for call in cursor.execute.call_args_list if 'finished_at=now()'in call.args[0])
        self.assertEqual(finish.args[1][0],'failed')
        self.assertNotIn('private-token',str(finish.args[1]))

    def test_worker_claims_with_lock_and_finishes_only_owned_lease(self):
        command, ns, cursor = self.worker()
        command.handle(limit=2, scheduled=False, provision_container=False)
        queries = cursor.execute.call_args_list
        self.assertIn('FOR UPDATE SKIP LOCKED', queries[0].args[0])
        self.assertIn("state='running' AND next_attempt_at < now()-interval '2 hours'", queries[0].args[0])
        self.assertIn('next_attempt_at=now()', queries[1].args[0])
        finish = next(call for call in queries if 'finished_at=now()' in call.args[0])
        self.assertIn('lease_id=%s', finish.args[0])
        self.assertIn('requested_at>started_at', finish.args[0])
        self.assertEqual(finish.args[1][0], 'complete')
        self.assertTrue(self.views.curriculum_teams_meeting_artifacts.call_args.args[0].session_result_force)
        ns['archive_series'].assert_called_once_with('S', lease_id=queries[1].args[1][0])
        ns['reconcile_component_links'].assert_called_once_with(
            'S', invalidate_curriculum_cache=ns['invalidate_curriculum_cache'])
        ns['sync_unmatched_attendance'].assert_called_once_with('S')

    def test_targeted_worker_limits_both_queued_and_expired_jobs_to_requested_series(self):
        command, ns, cursor = self.worker()
        command.handle(limit=2, scheduled=False, provision_container=False, live_session_ids=[' S ', 'S'])
        claim = cursor.execute.call_args_list[0]
        self.assertEqual(claim.args[1], [['S']])
        self.assertIn("interval '2 hours')) AND live_session_id=ANY(%s)", claim.args[0])
        self.assertIn('FOR UPDATE SKIP LOCKED', claim.args[0])
        ns['archive_series'].assert_called_once_with('S', lease_id=cursor.execute.call_args_list[1].args[1][0])

    def test_targeted_scheduled_worker_queues_only_requested_series(self):
        command, ns, cursor = self.worker(queued=False)
        command.handle(limit=2, scheduled=True, provision_container=False, live_session_ids=['S'])
        scheduled, claim = cursor.execute.call_args_list
        self.assertIn('AND o.live_session_id=ANY(%s)', scheduled.args[0])
        self.assertEqual(scheduled.args[1], [['S']])
        self.assertEqual(claim.args[1], [['S']])
        ns['archive_series'].assert_not_called()

    def test_discovery_does_not_exclude_early_or_late_recordings_by_planned_date(self):
        command, _, cursor = self.worker(queued=False)
        command.handle(limit=2, scheduled=True, provision_container=False)
        query = cursor.execute.call_args_list[0].args[0]
        selection = query.split('ON CONFLICT', 1)[0]
        self.assertNotIn('scheduled_end', selection)
        self.assertIn("coalesce(s.organizer_email,'')<>''", selection)
        self.assertIn("(coalesce(s.online_meeting_id,'')<>'' OR coalesce(s.join_url,'')<>'')", selection)
        # Archive discovery is historical evidence: an inactive parent does not
        # hide or prevent saving its session recordings.
        self.assertNotIn('m.deleted_at', selection)
        self.assertNotIn('m.is_programme_deleted', selection)
        self.assertNotIn(current_status_sql('m'), selection)
        self.assertIn("session_result_jobs.state='complete'", query)
        self.assertIn("interval '5 minutes'", query)
        self.assertIn("interval '24 hours'", query)
        self.assertIn("recent.live_session_id=session_result_jobs.live_session_id", query)
        self.assertIn("interval '48 hours'", query)

    def test_failed_job_requeues_for_newly_ended_session_even_before_attempts_are_exhausted(self):
        command, _, cursor = self.worker(queued=False)
        command.handle(limit=2, scheduled=True, provision_container=False)
        requeue = cursor.execute.call_args_list[0].args[0].split('ON CONFLICT', 1)[1]
        self.assertIn("session_result_jobs.state='failed'", requeue)
        self.assertIn("OR (session_result_jobs.attempts>=8", requeue)
        self.assertIn("session_result_jobs.finished_at < now()-interval '6 hours'", requeue)
        self.assertIn("session_result_jobs.finished_at < now()-interval '1 hour'", requeue)
        self.assertIn("pending_artifact.artifact_type IN ('recording','transcript')", requeue)
        self.assertIn("coalesce(pending_archive.status,'')<>'ready'", requeue)
        self.assertIn('later.live_session_id=session_result_jobs.live_session_id', requeue)
        self.assertIn("later.status NOT IN ('cancelled','deleted','superseded')", requeue)
        self.assertIn("later.scheduled_end > (session_result_jobs.finished_at AT TIME ZONE 'UTC')", requeue)
        self.assertIn("later.scheduled_end <= (now() AT TIME ZONE 'UTC')", requeue)
        self.assertLess(requeue.index('later.scheduled_end'), requeue.index('session_result_jobs.attempts>=8'))
        self.assertNotIn("session_result_jobs.state IN ('queued','running')", requeue)

    def test_default_worker_keeps_processing_the_shared_queue(self):
        command, _, cursor = self.worker(queued=False)
        command.handle(limit=2, scheduled=False, provision_container=False)
        claim = cursor.execute.call_args_list[0]
        self.assertNotIn('live_session_id=ANY', claim.args[0])
        self.assertEqual(claim.args[1], [])

    def test_legacy_scheduler_passes_explicit_series_scope_to_worker(self):
        cursor = Mock(); cursor.__enter__ = Mock(return_value=cursor); cursor.__exit__ = Mock(return_value=False)
        queryset = Mock()
        queryset.filter.return_value = queryset
        queryset.order_by.return_value.values_list.return_value = ['S']
        ns = {'BaseCommand': object, 'CommandError': RuntimeError, 'timedelta': timedelta,
              'timezone': types.SimpleNamespace(now=lambda: datetime(2026, 9, 16, tzinfo=timezone.utc)),
              'has_graph_credentials': lambda: True, 'call_command': Mock(),
              'LiveSessionOccurrence': types.SimpleNamespace(objects=queryset),
              'connections': {'default': types.SimpleNamespace(cursor=lambda: cursor)}}
        tree = ast.parse((ROOT / 'management/commands/sync_teams_meeting_artifacts.py').read_text(encoding='utf-8'))
        node = next(n for n in tree.body if isinstance(n, ast.ClassDef))
        exec(compile(ast.Module(body=[node], type_ignores=[]), 'scheduler', 'exec'), ns)
        command = ns['Command'](); command.stdout = Mock(); command.stderr = Mock()
        archive = types.ModuleType('coach_api.recording_archive')
        archive.archive_configured = Mock(return_value=False)
        with patch.dict(sys.modules, {'coach_api': types.ModuleType('coach_api'), 'coach_api.recording_archive': archive}):
            command.handle(lookback_hours=168, limit=1, coach_limit=1, skip_coach_meetings=True, live_session_ids=['S'])
        archive.archive_configured.assert_called_once_with()
        ns['call_command'].assert_called_once_with('process_session_results', limit=1, scheduled=True,
            live_session_ids=['S'], stdout=command.stdout, stderr=command.stderr)

    def test_partial_graph_success_archives_available_files_and_schedules_retry(self):
        command, ns, cursor = self.worker(partial=True)
        with self.assertRaises(RuntimeError) as retry:
            command.handle(limit=2, scheduled=False, provision_container=False)
        self.assertTrue(retry.exception.session_jobs_need_retry)
        self.assertEqual(retry.exception.failed_jobs, 1)
        ns['archive_series'].assert_called_once_with('S', lease_id=cursor.execute.call_args_list[1].args[1][0])
        finish = next(call for call in cursor.execute.call_args_list if 'finished_at=now()' in call.args[0])
        self.assertEqual(finish.args[1][0], 'failed')

    def test_archive_failure_can_recover_on_the_next_claimed_attempt(self):
        command, ns, cursor = self.worker()
        ns['archive_series'].side_effect = [['Recording transfer failed.'], []]

        with self.assertRaises(RuntimeError) as retry:
            command.handle(limit=1, scheduled=False, provision_container=False)
        self.assertTrue(retry.exception.session_jobs_need_retry)
        first_finish = cursor.execute.call_args_list[-1]
        self.assertEqual(first_finish.args[1][0], 'failed')
        ns['sync_post_lecture_feedback'].assert_not_called()

        # Model the queue granting the same series a later, fresh lease.
        cursor.fetchone.side_effect = [('S', True)]
        command.handle(limit=1, scheduled=False, provision_container=False)
        second_finish = cursor.execute.call_args_list[-1]
        self.assertEqual(second_finish.args[1][:2], ['complete', ''])
        self.assertNotEqual(first_finish.args[1][-1], second_finish.args[1][-1])
        self.assertEqual(ns['archive_series'].call_count, 2)
        ns['sync_post_lecture_feedback'].assert_called_once_with('S')

    def test_unexpected_transfer_exception_preserves_a_retryable_failure(self):
        command, ns, cursor = self.worker()
        ns['archive_series'].side_effect = RuntimeError('private transport credentials')

        with self.assertRaises(RuntimeError) as retry:
            command.handle(limit=1, scheduled=False, provision_container=False)

        self.assertTrue(retry.exception.session_jobs_need_retry)
        finish = cursor.execute.call_args_list[-1]
        self.assertEqual(finish.args[1][0], 'failed')
        self.assertNotIn('private transport credentials', finish.args[1][1])
        ns['sync_post_lecture_feedback'].assert_not_called()
        ns['reconcile_component_links'].assert_not_called()

    def test_link_repair_error_keeps_archive_and_retries_job(self):
        command, ns, cursor = self.worker()
        ns['reconcile_component_links'].side_effect = RuntimeError('private database error')
        with self.assertRaises(RuntimeError):
            command.handle(limit=2, scheduled=False, provision_container=False)
        ns['archive_series'].assert_called_once()
        finish = next(call for call in cursor.execute.call_args_list if 'finished_at=now()' in call.args[0])
        self.assertEqual(finish.args[1][0], 'failed')
        self.assertIn('Curriculum recording link repair failed.', finish.args[1][1])
        self.assertNotIn('private database error', finish.args[1][1])

    def test_graph_failure_summary_keeps_status_without_private_graph_details(self):
        command, _, _ = self.worker(queued=False)
        errors = command._sync_error_summary({'errors': [
            'Recording: Microsoft Graph GET users/private/onlineMeetings/private/recordings failed: HTTP 403; '
            'code=Forbidden; message=private tenant text',
            'Transcript: Microsoft Graph GET users/private/onlineMeetings/private/transcripts failed: HTTP 503',
        ]})
        self.assertEqual(errors, ['Recording sync failed (HTTP 403)', 'Transcript sync failed (HTTP 503)'])


if __name__ == '__main__':
    with patch('socket.socket', side_effect=AssertionError('Network forbidden')):
        unittest.main(verbosity=2)
