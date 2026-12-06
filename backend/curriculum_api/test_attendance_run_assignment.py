"""Exercise the real sync endpoint with synthetic storage and Graph doubles."""
import copy
import json
from contextlib import ExitStack, nullcontext
from datetime import datetime
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase
from . import views


class AttendanceRunAssignmentTests(SimpleTestCase):
    def setUp(self):
        self.series = {'id': 'SERIES', 'organizer_email': 'tutor@example.test',
                       'online_meeting_id': 'MEETING', 'join_url': '', 'module_catalogue_id': 'MODULE'}
        self.occurrences = [
            {'id': 'CURRENT', 'live_session_id': 'SERIES', 'session_number': 11, 'status': 'scheduled',
             'scheduled_start': datetime(2026, 12, 4, 9), 'scheduled_end': datetime(2026, 12, 4, 11)},
            {'id': 'FUTURE', 'live_session_id': 'SERIES', 'session_number': 12, 'status': 'scheduled',
             'scheduled_start': datetime(2026, 12, 11, 9), 'scheduled_end': datetime(2026, 12, 11, 11)},
        ]
        self.launches = [{'id': 'WRONG-JOIN', 'occurrence_id': 'FUTURE',
                          'launched_at': datetime(2026, 12, 4, 8, 47), 'attendance_report_id': 'REPORT'}]
        self.records = {}
        self.report = {'id': 'REPORT', 'meetingStartDateTime': '2026-12-04T08:48:00Z',
                       'meetingEndDateTime': '2026-12-04T11:09:00Z', 'totalParticipantCount': 30}
        self.header = dict(self.report)
        self.detail = {**self.report, 'attendanceRecords': [{
            'id': 'PARTICIPANT', 'emailAddress': 'learner@example.test',
            'totalAttendanceInSeconds': 8400, 'attendanceIntervals': [{
                'joinDateTime': '2026-12-04T08:49:00Z', 'leaveDateTime': '2026-12-04T11:09:00Z'}],
        }]}
        stack = ExitStack()
        self.addCleanup(stack.close)
        for target, kwargs in [
            ('curriculum_api.meetings.api.artifact_composition.schema_gate.require_tables', {}),
            ('coach_api.views.has_graph_credentials', {'return_value': True}),
            ('coach_api.views.get_graph_settings', {'return_value': {'base_url': 'https://graph.microsoft.com/v1.0'}}),
            ('coach_api.views.microsoft_graph_request', {'side_effect': self.graph}),
            ('curriculum_api.meetings.api.artifact_composition.authoring_fetch_all', {'side_effect': self.read}),
            ('curriculum_api.meetings.api.artifact_composition.update_authoring_rows', {'side_effect': self.update}),
            ('curriculum_api.meetings.api.artifact_composition.authoring_upsert', {'side_effect': self.upsert}),
            ('curriculum_api.meetings.api.artifact_composition.authoring_delete', {'side_effect': AssertionError('Unexpected delete')}),
            ('curriculum_api.meetings.api.artifact_composition.transaction.atomic', {'side_effect': nullcontext}),
            ('curriculum_api.meetings.api.artifact_composition.live_session_join_launches', {'side_effect': lambda group: copy.deepcopy(self.launches)}),
            ('curriculum_api.meetings.api.artifact_composition.resolve_directory_accounts', {'return_value': {'resolved': 0, 'notFound': 0, 'denied': 0}}),
            ('curriculum_api.teams_dial_in.remember_teams_dial_in', {}),
            ('curriculum_api.teams_calendar_integrity.note_completion', {}),
            ('curriculum_api.teams_calendar_integrity.note_premature_run', {}),
            ('curriculum_api.teams_calendar_integrity.note_reopened_by_sync', {}),
            ('learner_api.teams_attendance.sync_verified_teams_attendance_reporting', {'return_value': 1}),
        ]:
            stack.enter_context(patch(target, **kwargs))

    def read(self, table, where='', params=None, *args):
        if table == views.LIVE_SESSIONS_TABLE:
            return [copy.deepcopy(self.series)]
        if table == views.LIVE_SESSION_OCCURRENCES_TABLE:
            return copy.deepcopy(self.occurrences)
        if table == views.LIVE_SESSION_ATTENDANCE_TABLE:
            field = 'occurrence_id' if 'occurrence_id' in where else 'id'
            return [copy.deepcopy(r) for r in self.records.values() if r[field] == params[0]]
        raise AssertionError(f'Unexpected table read: {table}')

    def update(self, table, where, params, values):
        rows = self.occurrences if table == views.LIVE_SESSION_OCCURRENCES_TABLE else self.launches
        assert table in (views.LIVE_SESSION_OCCURRENCES_TABLE, views.LIVE_SESSION_JOIN_LAUNCHES_TABLE)
        next(r for r in rows if r['id'] == params[0]).update(values)

    def upsert(self, table, keys, values):
        assert table == views.LIVE_SESSION_ATTENDANCE_TABLE
        self.records[values['id']] = copy.deepcopy(values)

    def graph(self, method, path, **kwargs):
        self.assertEqual(method, 'GET')
        if path.endswith('/attendanceReports'):
            return {'value': [copy.deepcopy(self.header)]}
        if '/attendanceReports/REPORT?' in path:
            return copy.deepcopy(self.detail)
        if path.endswith(('/recordings', '/transcripts')):
            return {'value': []}
        raise AssertionError(f'Unexpected Graph request: {path}')

    def sync(self):
        request = RequestFactory().post('/')
        request.session_result_worker = True
        request.session_result_force = True
        response = views.curriculum_teams_meeting_artifacts(request, 'SERIES')
        self.assertEqual(response.status_code, 200, response.content)
        return json.loads(response.content)

    def test_actual_report_is_saved_to_due_session_and_resync_is_idempotent(self):
        self.assertEqual(self.sync()['synced']['attendanceReports'], 1)
        self.assertEqual(self.occurrences[0]['attendance_report_id'], 'REPORT')
        self.assertEqual(self.occurrences[1]['status'], 'scheduled')
        self.assertNotIn('attendance_report_id', self.occurrences[1])
        self.assertEqual({r['occurrence_id'] for r in self.records.values()}, {'CURRENT'})
        self.sync()
        self.assertEqual(len(self.records), 1)
        record = next(iter(self.records.values()))
        self.assertEqual(record['total_attendance_seconds'], 8400)

    def test_detail_rechecks_assignment_when_list_has_no_end(self):
        self.header.pop('meetingEndDateTime')
        self.sync()
        self.assertEqual(self.occurrences[0]['attendance_report_id'], 'REPORT')
        self.assertEqual({r['occurrence_id'] for r in self.records.values()}, {'CURRENT'})

    def test_valid_unbound_click_is_bound_only_after_completed_report_is_accepted(self):
        self.launches[0].update(occurrence_id='CURRENT', attendance_report_id='')
        self.sync()
        self.assertEqual(self.launches[0]['attendance_report_id'], 'REPORT')
        self.assertEqual(self.occurrences[0]['attendance_report_id'], 'REPORT')

    def test_explicit_graph_offset_has_the_same_assignment_as_utc(self):
        self.header.update(meetingStartDateTime='2026-12-04T10:48:00+02:00',
                           meetingEndDateTime='2026-12-04T13:09:00+02:00')
        self.detail.update(self.header)
        self.sync()
        self.assertEqual(self.occurrences[0]['attendance_report_id'], 'REPORT')
        self.assertEqual(self.occurrences[1]['status'], 'scheduled')

    def test_ongoing_report_does_not_bind_a_click_or_mark_attendance(self):
        self.launches[0]['attendance_report_id'] = ''
        self.detail.pop('meetingEndDateTime')
        self.assertEqual(self.sync()['synced']['attendanceReports'], 0)
        self.assertFalse(self.records)
        self.assertEqual(self.launches[0]['attendance_report_id'], '')
        self.assertTrue(all(r['status'] == 'scheduled' for r in self.occurrences))

    def test_short_pre_session_test_open_is_not_bound_or_counted(self):
        self.launches[0]['attendance_report_id'] = ''
        self.detail.update(meetingStartDateTime='2026-12-04T08:42:00Z',
                           meetingEndDateTime='2026-12-04T08:43:00Z', totalParticipantCount=1)
        self.assertEqual(self.sync()['synced']['attendanceReports'], 0)
        self.assertFalse(self.records)
        self.assertEqual(self.launches[0]['attendance_report_id'], '')
