"""Real isolated-DB discovery regressions; Graph and delivery side effects are doubled."""
import json
from datetime import datetime
from unittest.mock import patch

from django.db import connection
from django.test import RequestFactory

from . import views
from .tests import CurriculumTeamsRequestTestCase


class ArtifactOccurrenceRecoveryTests(CurriculumTeamsRequestTestCase):
    def setUp(self):
        views.reset_schema_ready_flags()
        views.ensure_module_authoring_tables()
        views.ensure_live_sessions_table()
        self.prepare_teams_fixtures('PROG-RESTORE')
        views.ensure_live_session_tracking_tables()
        self.series = {'id': 'LIVE-RECOVERY', 'organizer_email': 'tutor@example.invalid',
                       'online_meeting_id': 'meeting-recovery', 'status': 'active',
                       'timezone': 'GMT Standard Time'}
        views.authoring_upsert(views.LIVE_SESSIONS_TABLE, ['id'], self.series)
        self.current = {'id': 'OCC-RECOVERY-CURRENT', 'live_session_id': self.series['id'], 'session_number': 8,
                        'scheduled_start': datetime(2026, 11, 27, 9), 'scheduled_end': datetime(2026, 11, 27, 11),
                        'status': 'scheduled'}
        self.future = {**self.current, 'id': 'OCC-RECOVERY-FUTURE', 'session_number': 9,
                       'scheduled_start': datetime(2026, 12, 4, 9), 'scheduled_end': datetime(2026, 12, 4, 11)}
        for occurrence in (self.current, self.future):
            views.authoring_upsert(views.LIVE_SESSION_OCCURRENCES_TABLE, ['id'], occurrence)
        views.authoring_upsert(views.LIVE_SESSION_JOIN_LAUNCHES_TABLE, ['id'], {
            'id': 'JOIN-FUTURE', 'live_session_id': self.series['id'], 'occurrence_id': self.future['id'],
            'launched_at': datetime(2026, 11, 27, 8, 18),
        })
        self.window = {'createdDateTime': '2026-11-27T08:25:21Z', 'endDateTime': '2026-11-27T10:55:05Z',
                       'callId': 'call-recovery', 'contentCorrelationId': 'content-recovery'}

    def discover(self, *, transcript_id='transcript-recovery'):
        def graph(method, path, **kwargs):
            self.assertEqual(method, 'GET')
            if path.endswith('/recordings'):
                return {'value': [{**self.window, 'id': 'recording-recovery'}]}
            if path.endswith('/transcripts'):
                return {'value': [{**self.window, 'id': transcript_id}]}
            if path.endswith('/attendanceReports'):
                return {'value': []}
            if path.endswith('/onlineMeetings/meeting-recovery'):
                return {'id': 'meeting-recovery'}
            raise AssertionError('Unexpected Graph route in isolated recovery test')
        request = RequestFactory().post('/internal/artifact-recovery/')
        request.session_result_worker = True
        with patch('coach_api.views.has_graph_credentials', return_value=True), \
                patch('coach_api.views.get_graph_settings', return_value={'base_url': 'https://graph.microsoft.com/v1.0', 'tenant_id': 'synthetic'}), \
                patch('coach_api.views.microsoft_graph_request', side_effect=graph), \
                patch.object(views, 'resolve_directory_accounts', return_value={}):
            response = views.curriculum_teams_meeting_artifacts(request, self.series['id'])
        self.assertEqual(response.status_code, 200, response.content)
        return views.authoring_fetch_all(views.LIVE_SESSION_ARTIFACTS_TABLE,
                                         'occurrence_id IN (%s,%s)', [self.current['id'], self.future['id']])

    def test_future_join_does_not_discard_recording_or_steal_transcript(self):
        rows = self.discover()
        self.assertEqual({row['artifact_type'] for row in rows}, {'recording', 'transcript'})
        self.assertEqual({row['occurrence_id'] for row in rows}, {self.current['id']})
        for row in rows:
            metadata = views.parse_json_value(row['metadata'], {})
            self.assertEqual(metadata['lmsSessionNumber'], 8)
            self.assertEqual(metadata['joinLaunchId'], '')

    def test_repeated_discovery_keeps_one_artifact_identity_per_file(self):
        first = self.discover()
        second = self.discover()
        self.assertEqual({row['id'] for row in first}, {row['id'] for row in second})
        self.assertEqual(len(second), 2)

    def test_reviewed_occurrence_repair_keeps_the_original_artifact_id_on_resync(self):
        views.upsert_live_session_artifact(self.future, 'transcript', {**self.window, 'id': 'transcript-recovery'})
        old = views.authoring_fetch_all(views.LIVE_SESSION_ARTIFACTS_TABLE, 'occurrence_id=%s', [self.future['id']])[0]
        with connection.cursor() as cursor:
            cursor.execute('''INSERT INTO curriculum.session_result_archive
                (artifact_id,occurrence_id,container,blob_name,status,transcript_text)
                VALUES (%s,%s,'synthetic-private','original/session-9.vtt','ready','Synthetic saved transcript')''',
                           [old['id'], self.future['id']])
            self.addCleanup(self.clear_archive, old['id'])
            cursor.execute('UPDATE curriculum.live_session_artifacts SET occurrence_id=%s WHERE id=%s',
                           [self.current['id'], old['id']])
            cursor.execute('UPDATE curriculum.session_result_archive SET occurrence_id=%s WHERE artifact_id=%s',
                           [self.current['id'], old['id']])
        rows = self.discover()
        transcript = next(row for row in rows if row['artifact_type'] == 'transcript')
        self.assertEqual(transcript['id'], old['id'])
        self.assertEqual(transcript['occurrence_id'], self.current['id'])
        with connection.cursor() as cursor:
            cursor.execute('''SELECT artifact_id,occurrence_id,container,blob_name,transcript_text
                FROM curriculum.session_result_archive WHERE artifact_id=%s''', [old['id']])
            self.assertEqual(cursor.fetchone(), (old['id'], self.current['id'], 'synthetic-private',
                                                 'original/session-9.vtt', 'Synthetic saved transcript'))

    def clear_archive(self, artifact_id):
        with connection.cursor() as cursor:
            cursor.execute('DELETE FROM curriculum.session_result_archive WHERE artifact_id=%s AND container=%s',
                           [artifact_id, 'synthetic-private'])

    def test_changed_graph_id_does_not_restore_a_retired_copy_in_an_earlier_week(self):
        self.window.update(createdDateTime='2026-12-04T08:55:00Z', endDateTime='2026-12-04T10:55:00Z')
        for occurrence in (self.current, self.future):
            views.upsert_live_session_artifact(occurrence, 'transcript', {**self.window, 'id': 'old-transcript'})
        views.remove_artifact_from_wrong_occurrences([self.current, self.future], self.future,
                                                     'transcript', {'id': 'old-transcript'})
        rows = self.discover(transcript_id='new-transcript')
        from .meetings.domain.session_media_policy import active_artifacts
        transcripts = [row for row in active_artifacts(rows) if row['artifact_type'] == 'transcript']
        self.assertEqual(len(transcripts), 1)
        self.assertEqual(transcripts[0]['occurrence_id'], self.future['id'])
        self.assertEqual(transcripts[0]['graph_artifact_id'], 'new-transcript')

    def test_archived_duplicate_in_another_week_does_not_break_discovery_or_erase_evidence(self):
        for occurrence in (self.current, self.future):
            views.upsert_live_session_artifact(occurrence, 'transcript', {**self.window, 'id': 'transcript-recovery'})
        before = views.authoring_fetch_all(views.LIVE_SESSION_ARTIFACTS_TABLE,
                                          'artifact_type=%s', ['transcript'])
        self.assertEqual(len(before), 2)
        for row in before:
            with connection.cursor() as cursor:
                cursor.execute('''INSERT INTO curriculum.session_result_archive
                    (artifact_id,occurrence_id,container,blob_name,status,transcript_text)
                    VALUES (%s,%s,'synthetic-private',%s,'ready','Synthetic original transcript')''',
                               [row['id'], row['occurrence_id'], row['id'] + '.vtt'])
            self.addCleanup(self.clear_archive, row['id'])
        rows = self.discover()
        from .meetings.domain.session_media_policy import active_artifacts, retained_occurrence_copy
        current = [row for row in active_artifacts(rows) if row['artifact_type'] == 'transcript']
        retained = [row for row in rows if retained_occurrence_copy(row)]
        self.assertEqual(len(current), 1)
        self.assertEqual(current[0]['occurrence_id'], self.current['id'])
        self.assertEqual(len(retained), 1)
        self.assertEqual(retained[0]['occurrence_id'], self.future['id'])
        marker = views.parse_json_value(retained[0]['metadata'], {})['lmsRetainedDuplicate']
        self.assertEqual(marker['targetOccurrenceId'], self.current['id'])
        self.assertEqual(retained[0]['artifact_type'], 'transcript')
        self.assertEqual({row['id'] for row in self.discover()}, {row['id'] for row in rows})
        with connection.cursor() as cursor:
            cursor.execute('''SELECT artifact_id,occurrence_id,blob_name,transcript_text
                FROM curriculum.session_result_archive WHERE artifact_id=ANY(%s)''',
                           [[row['id'] for row in before]])
            self.assertEqual(set(cursor.fetchall()), {(row['id'], row['occurrence_id'],
                row['id'] + '.vtt', 'Synthetic original transcript') for row in before})
