"""Synthetic summary regressions; no database or external-service access."""
import json
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import RequestFactory, SimpleTestCase
from django.utils import timezone as django_timezone

from curriculum_api.schema_compat import active_condition
from curriculum_api.week_visibility import visible_child_sql, visible_week_sql
from . import lecture_progress as progress
from .attendance_lectures import build_lectures, session_key
from .attendance_rules import attendance_outcome
from .live_attendance_reporting import project_live_attendance


class LectureProgressSummaryTests(SimpleTestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 6, 12, tzinfo=timezone.utc)
        self.source = SimpleNamespace(id=101)
        self.enterContext(django_timezone.override('Europe/London'))
        self.enterContext(patch.object(progress.timezone, 'now', return_value=self.now))
        self.register = self.enterContext(patch.object(progress, 'lecture_register', return_value=[]))
        self.assigned = self.enterContext(patch.object(progress, 'read_assigned_modules', return_value=[{'id': 'M1', 'title': 'Module'}]))
        self.components = self.enterContext(patch.object(progress, 'read_classifications', return_value=[]))
        self.timeline = self.enterContext(patch.object(progress, 'delivery_timeline', return_value=('live', [])))
        # Fetching the old workspace/activity bundles would defeat this endpoint.
        for name in ('read_workspace', 'read_native_components', 'read_legacy_metadata', '_direct_progress_records'):
            self.enterContext(patch('learner_api.attendance_lectures.' + name, side_effect=AssertionError('Full content read')))

    def row(self, key, status='present', **extra):
        start = self.now - timedelta(days=2)
        if status == 'upcoming':
            start = self.now + timedelta(days=2)
        elif status == 'in_progress':
            start = self.now - timedelta(hours=1)
        return {'session_id': key, 'source': 'microsoft-teams', 'module_catalogue_id': 'M1',
                'module_title': 'Module', 'learner_id': 101, 'session_date': start.date(),
                'session_start_time': start.time(), 'session_end_time': (start + timedelta(hours=2)).time(),
                'scheduled_start': start, 'scheduled_end': start + timedelta(hours=2),
                'attendance_status': status, 'updated_at': None, **extra}

    def component(self, key, **settings):
        return {'id': 'component-' + key, 'module_catalogue_id': 'M1', 'type': 'live_session',
                'settings': {'teamsOccurrenceId': key, **settings}}

    def read(self, rows):
        self.register.return_value = rows
        original = deepcopy(rows)
        result = progress.read_lecture_progress(self.source)
        self.assertEqual(rows, original)
        self.register.assert_called_with(self.source)
        self.timeline.assert_called_with(101)
        return result

    def test_full_plan_counts_and_explicit_exclusions(self):
        rows = [self.row(str(i), 'present' if i < 11 else 'absent' if i < 13 else 'upcoming') for i in range(16)]
        self.assertEqual(self.read(rows)['programme'], dict(attended=11, total=16, absent=2,
                         upcoming=3, inProgress=0, unmarked=0, percent=68.8))
        self.components.return_value = [self.component('0', countsTowardLectureProgress=False),
                                        self.component('11', countsTowardLectureProgress=False)]
        result = self.read(rows)
        self.assertEqual(result['programme'], dict(attended=10, total=14, absent=1,
                         upcoming=3, inProgress=0, unmarked=0, percent=71.4))
        self.assertEqual(result['modules'], [{'moduleIds': ['native:M1'], 'progress': result['programme']}])

    def test_late_unknown_active_future_cancelled_and_duplicates(self):
        rows = [self.row(str(i), status) for i, status in enumerate(['late', 'unmarked', 'in_progress', 'upcoming', 'cancelled'])]
        rows += [rows[0], self.row('cancelled-series', live_session_status='canceled')]
        self.assertEqual(self.read(rows)['programme'], dict(attended=1, total=4, absent=0,
                         upcoming=1, inProgress=1, unmarked=1, percent=25))

    def test_matches_full_workspace_live_outcomes_including_recordings_and_recovery(self):
        rows = [self.row('recorded', 'absent', attendance_basis='recorded', effective_attendance=1,
                         effective_attendance_status='present', raw_attendance_status='absent'),
                self.row('recovered', 'absent', effective_attendance=1, effective_attendance_status='made_up'),
                self.row('unmarked', 'unmarked'), self.row('upcoming', 'upcoming')]
        full = build_lectures(rows, {}, [], [], 'commercial', 101)
        outcomes = {f"{session_key(row)}-{row['session_date'].isoformat()}": attendance_outcome(row, self.now)
                    for row in project_live_attendance(rows, ('live', []), now=self.now)}
        # These are the live status/count fields consumed by the existing client.
        expected_attended = sum(outcomes[row['id']] == ('present', True) for row in full)
        expected_absent = sum(outcomes[row['id']] == ('absent', True) for row in full)
        result = self.read(rows)['programme']
        self.assertEqual((result['attended'], result['absent'], result['total']),
                         (expected_attended, expected_absent, len(full)))
        self.assertEqual(result, dict(attended=1, absent=1, total=4, upcoming=1, unmarked=1, inProgress=0, percent=25))
        self.timeline.return_value = ('lazy', [])
        self.assertEqual(self.read(rows)['programme']['absent'], 0)

    def test_does_not_mix_same_name_deliveries_and_keeps_empty_assignments(self):
        self.assigned.return_value += [{'id': 'M2', 'title': 'Module'}, {'id': 'empty', 'title': 'Empty'}]
        result = self.read([self.row('a'), self.row('b', 'absent', module_catalogue_id='M2'),
                            self.row('old', 'absent', source='kbc-attendance')])
        grouped = {tuple(item['moduleIds']): item['progress'] for item in result['modules']}
        self.assertEqual(grouped[('native:M1',)]['attended'], 1)
        self.assertEqual(grouped[('native:M2',)]['absent'], 1)
        self.assertEqual(grouped[('legacy:module',)]['absent'], 1)
        self.assertIsNone(grouped[('native:empty',)]['percent'])
        self.assertEqual(result['programme']['percent'], 33.3)

    def test_explicit_dr_alias_groups_and_learning_only_exclusions(self):
        self.assigned.return_value += [{'id': 'K', 'title': 'Professional – KSBs'}, {'id': 'S', 'title': 'Safeguarding for learners'}]
        result = self.read([self.row('current'), self.row('old', source='kbc-attendance', module_title='Dr. Module'),
                            self.row('ksb', module_catalogue_id='K', module_title='Different title'),
                            self.row('safe', module_catalogue_id='S', module_title='Safeguarding for learners')])
        self.assertEqual(result['programme']['total'], 2)
        grouped = next(item for item in result['modules'] if 'native:M1' in item['moduleIds'])
        self.assertEqual(set(grouped['moduleIds']), {'native:M1', 'legacy:dr. module'})
        self.assertEqual(grouped['progress']['total'], 2)

    def test_classification_uses_exact_occurrence_module_and_ambiguity_rules(self):
        self.components.return_value = [self.component('a', countsTowardLectureProgress=False)]
        self.assertEqual(self.read([self.row('a'), self.row('b')])['programme']['total'], 1)
        self.components.return_value += [self.component('a')]
        self.assertEqual(self.read([self.row('a')])['programme']['total'], 1)
        self.components.return_value = [self.component('a', countsTowardLectureProgress=False)]
        self.assertEqual(self.read([self.row('a', module_catalogue_id='M2')])['programme']['total'], 1)

    def test_rounding_and_no_lectures(self):
        rows = [self.row(str(i), 'present' if i == 0 else 'absent') for i in range(16)]
        self.assertEqual(self.read(rows)['programme']['percent'], 6.3)
        self.assertEqual(self.read([])['programme'], dict(attended=0, absent=0, total=0,
                         upcoming=0, inProgress=0, unmarked=0, percent=None))

    def test_classification_query_only_reads_live_mapping_fields(self):
        # Call the real reader with a database double, bypassing the fixture stub.
        cursor = MagicMock()
        cursor.__enter__.return_value = cursor
        with patch.object(progress, 'connections', {'enrolment': SimpleNamespace(cursor=lambda: cursor)}), \
             patch.object(progress, 'dict_rows', return_value=[{'id': 'a', 'settings_json': {'countsTowardLectureProgress': False}}]):
            result = REAL_CLASSIFICATIONS(['M1'])
        self.assertFalse(result[0]['settings']['countsTowardLectureProgress'])
        sql, parameters = cursor.execute.call_args.args
        self.assertEqual(parameters, [['M1']])
        self.assertIn("c.type='live_session'", sql)
        self.assertIn(visible_child_sql('c'), sql)
        self.assertIn(visible_week_sql('w'), sql)
        self.assertIn(active_condition('p'), sql)
        self.assertIn('JOIN curriculum.modules m ON m.module_catalogue_id=c.module_catalogue_id', sql)
        self.assertIn('JOIN curriculum.programmes p ON p.programme_id=m.programme_id', sql)
        for field in ('c.deleted_at', 'w.deleted_at', 'is_programme_deleted',
                      'c.title', 'c.description', 'c.ksb_mappings', 'progress_entries'):
            self.assertNotIn(field, sql)


REAL_CLASSIFICATIONS = progress.read_classifications


class LectureProgressEndpointTests(SimpleTestCase):
    def call(self, *, kind='commercial', role='learner', subject=101, missing=False, error=None, method='get'):
        account = SimpleNamespace(role=role, subject_id=subject) if role else None
        source = SimpleNamespace(id=101, email='synthetic@example.test')
        model = MagicMock()
        model.all_learners.filter.return_value.only.return_value.first.return_value = None if missing else source
        request = getattr(RequestFactory(), method)(f'/learner_api/attendance/{kind}/101/progress/')
        request.login_account = account
        with patch('login.permissions._auth_gate_enabled', return_value=True), \
             patch('login.permissions.authenticate_request', return_value=account), \
             patch.dict(progress.SOURCE_MODELS, {'commercial': model, 'apprenticeship': model}), \
             patch('learner_api.catchup_outcomes.sync_catchup_outcomes') as sync, \
             patch.object(progress, 'read_lecture_progress', return_value={'programme': {}, 'modules': []}, side_effect=error) as read, \
             patch.object(progress.log, 'exception') as logged:
            response = progress.lecture_progress(request, kind=kind, learner_id=101)
        return response, model, read, sync, logged

    def test_self_staff_admin_for_both_learner_types(self):
        for kind in ('commercial', 'apprenticeship'):
            for role, subject in [('learner', 101), ('staff', 7), ('admin', 8)]:
                with self.subTest(kind=kind, role=role):
                    response, model, read, sync, _ = self.call(kind=kind, role=role, subject=subject)
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response['Cache-Control'], 'private, no-store')
                    self.assertEqual(set(json.loads(response.content)), {'programme', 'modules'})
                    model.all_learners.filter.assert_called_once_with(pk=101)
                    read.assert_called_once()
                    # Home summaries are explicitly read-only; settlement stays
                    # in the existing attendance workflows.
                    sync.assert_not_called()

    def test_other_learner_employer_and_signed_out_are_denied_before_reads(self):
        for role, subject, status in [('learner', 102, 404), ('employer', 101, 403), (None, 101, 401)]:
            response, model, read, sync, _ = self.call(role=role, subject=subject)
            self.assertEqual(response.status_code, status)
            model.all_learners.filter.assert_not_called()
            read.assert_not_called()
            sync.assert_not_called()

    def test_missing_unknown_post_and_read_failure(self):
        for kwargs, status in [({'missing': True}, 404), ({'kind': 'unknown'}, 404),
                               ({'method': 'post'}, 405), ({'error': RuntimeError('Read failed')}, 502)]:
            response, _, _, _, logged = self.call(**kwargs)
            self.assertEqual(response.status_code, status)
            if status == 502:
                self.assertNotIn('programme', json.loads(response.content))
                logged.assert_called_once_with(
                    'Could not read lecture progress for learner %s', 101,
                )

    def test_route_resolves_to_protected_summary_view(self):
        from django.urls import resolve
        match = resolve('/learner_api/attendance/commercial/101/progress/')
        self.assertIs(match.func, progress.lecture_progress)
