"""R7-02 endpoint tests with the real KBC SQL reader and attendance projections.

Use scripts/test_required_attendance_postgres.py. LMS readers return synthetic
owned records; the external attendance dependency is a disposable PostgreSQL.
"""
import json
import os
import unittest
from contextlib import ExitStack
from copy import deepcopy
from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import psycopg
from django.conf import settings
from django.db import connection
from django.test import RequestFactory, override_settings

from learner_api import attendance, attendance_lectures, employer_portal, home_progress, mobile, overview_week
from learner_api.live_session_progress import project_live_credits
from learner_api.required_attendance import read_required_attendance


NOW = datetime(2026, 12, 12, 12, tzinfo=timezone.utc)
ERROR = {'error': 'Attendance is temporarily unavailable. Please try again.'}


class RequiredAttendancePostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        port = getattr(settings, 'R702_ISOLATED_POSTGRES_PORT', None)
        if not port or connection.settings_dict['HOST'] != '127.0.0.1' or int(connection.settings_dict['PORT']) != port:
            raise RuntimeError('Use the verified isolated R7-02 runner')
        with connection.cursor() as cursor:
            cursor.execute("SELECT to_regclass('public.kbc_attendance')")
            assert cursor.fetchone()[0] is None, 'Fresh synthetic database required'
            cursor.execute('''CREATE TABLE public.kbc_attendance (
                "ID" text, "Email" text, "key" text, "date" date, "Attendance" integer,
                attendance_status text, module text, lecture_name text, created_at timestamp)''')
            cursor.execute('''INSERT INTO public.kbc_attendance VALUES
                ('501','one@example.invalid','history-present','2026-10-01',1,'present','M1','Historical one',NULL),
                ('501','one@example.invalid','history-absent','2026-10-02',0,'absent','M1','Historical two',NULL),
                ('501','one@example.invalid','history-late','2026-10-03',1,'late','M1','Historical three',NULL),
                ('999','one@example.invalid','foreign','2026-10-04',1,'present','M1','Other learner',NULL)''')

    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(override_settings(KBC_MOBILE_API_ENABLED=True,
            LEARNER_HOME_SHARED_READ_MODEL_ENABLED=False))
        self.owner = {'id': 248, 'enrolment_id': 101, 'email': 'one@example.invalid',
                      'aptem_id': 501, 'otjh_status': 'On track', 'start_date': date(2026, 9, 1)}
        self.source = SimpleNamespace(pk=101, id=101, email='one@example.invalid',
            username='Synthetic Learner', aptem_id='501', learner_type='commercial',
            _canonical_profile=self.owner)
        self.profile = SimpleNamespace(pk=248, id=248, enrolment_id=101)
        self.account = SimpleNamespace(pk=1, role='learner', subject_type='learner',
                                       subject_id=101, is_active=True)
        self.metrics = {'otjh': {'actual': 12.5, 'completed_actual': 12.5, 'planned': 50},
                        'programme': {'completed': 1, 'total': 2, 'status': 'ready'}}
        self.scheduled = [{
            'session_id': 'occ-1', 'occurrence_id': 'occ-1', 'live_session_id': 'series-1',
            'module_catalogue_id': 'M1', 'module_title': 'M1', 'session_number': 1,
            'session_date': date(2026, 11, 1), 'attendance_report_id': 'report-1',
            'scheduled_start': datetime(2026, 11, 1, 10, tzinfo=timezone.utc),
            'scheduled_end': datetime(2026, 11, 1, 12, tzinfo=timezone.utc),
            'attendance_status': 'unmarked', 'source': 'microsoft-teams', 'updated_at': None,
        }]
        self.live = [{**self.scheduled[0], 'learner_id': 101, 'attendance_status': 'present',
                      'attended_seconds': 600, 'attendance_basis': 'teams', 'source': 'live-register'}]
        self.replace('django.utils.timezone.now', return_value=NOW)
        self.replace('login.permissions.authenticate_request', side_effect=lambda request: self.account)
        self.replace('login.permissions._auth_gate_enabled', return_value=True)
        self.replace('learner_api.mobile.authenticate_request', side_effect=lambda request: self.account)
        self.replace('learner_api.mobile.session_unreadable', return_value=False)
        self.replace('learner_api.mobile.auth_gate_enabled', return_value=True)
        self.replace('learner_api.mobile.refusal_for', return_value=None)
        self.source_model = MagicMock()
        self.source_model.DoesNotExist = mobile.EnrolmentUser.DoesNotExist
        self.source_model.all_learners.only.return_value.get.return_value = self.source
        self.source_model.all_learners.filter.return_value.only.return_value = [self.source]
        self.replace('learner_api.overview_week.SOURCE_MODELS', {
            'commercial': self.source_model, 'apprenticeship': self.source_model})
        self.replace('learner_api.mobile.EnrolmentUser.all_learners.get', return_value=self.source)
        profile_query = self.replace('learner_api.mobile.LearnerProfile.objects.filter')
        profile_query.return_value.only.return_value.__getitem__.return_value = [self.profile]
        profile_query.return_value.exists.return_value = True
        self.replace('learner_api.mobile._selected_module', return_value='M1')
        self.replace('learner_api.mobile._mobile_progress', return_value=({}, []))
        from learner_api.mobile_progress import measured_time
        self.replace('learner_api.mobile.measured_time',
                     side_effect=lambda rows, module: measured_time(rows, module, now=NOW))
        self.replace('learner_api.overview_week.connections', {'enrolment': MagicMock()})
        self.replace('learner_api.overview_week._direct_progress_records', return_value=[])
        self.replace('learner_api.subject_cache.subject_rows', return_value=[])
        self.replace('learner_api.overview_week.rows', return_value=[])
        self.replace('learner_api.overview_week.read_builder_activity_dates', return_value={})
        self.replace('learner_api.home_progress.connections', {'enrolment': MagicMock()})
        self.replace('learner_api.home_progress.rows', return_value=[])
        self.dates = self.replace('learner_api.home_progress._group_dates',
                                 return_value=(date(2026, 9, 1), date(2027, 9, 1), 'learner'))
        self.replace('learner_api.canonical_learning.metrics', return_value=self.metrics)
        self.replace('learner_api.module_progress.canonical_module_progress',
                     return_value=[{'completed': 1, 'total': 2}])
        # Home now gets catalogue counts through this canonical reader. The
        # attendance contract still uses synthetic LMS inputs and real KBC SQL.
        self.replace('learner_api.learning_progress.read_learning_progress', return_value={
            'activities': {'completed': 1, 'total': 2},
            'moduleTotals': {'completed': 0, 'total': 1}, 'freeCourses': None,
        })
        self.replace('learner_api.monthly_actuals.monthly_snapshot', return_value=None)
        self.replace('learner_api.home_free_courses.actual_hours', return_value=0)
        self.replace('learner_api.attendance._live_register_rows', return_value=self.live)
        self.replace('learner_api.attendance.fetch_verified_teams_attendance_rows', return_value=[])
        self.replace('learner_api.attendance_lectures.read_native_occurrences', return_value=self.scheduled)
        self.replace('learner_api.attendance_lectures.read_cancelled_native_occurrences', return_value=[])
        for name in ('shared_teams_attendance.apply_shared_attendance',
                     'parallel_attendance.apply_parallel_attendance',
                     'recorded_attendance.apply_recorded_attendance',
                     'attendance_lectures._apply_completed_catchups',
                     'attendance_lectures._apply_coach_source_adjustments',
                     'attendance_confirmation.apply_confirmations'):
            self.replace('learner_api.' + name, side_effect=lambda rows, *a, **kw: rows)
        self.replace('learner_api.attendance_confirmation.read_confirmations', return_value=[])
        self.replace('learner_api.employer_portal._employer_or_404', return_value=(SimpleNamespace(pk=7), None))
        self.replace('learner_api.employer_portal.SOURCE_MODELS', {'apprenticeship': self.source_model})
        self.replace('learner_api.employer_portal._employer_profile_values', return_value=[self.owner])
        self.replace('learner_api.employer_portal._read_employer_module_progress',
                     return_value=[{'completed': 1, 'total': 2}])
        self.replace('learner_api.employer_portal._read_employer_home_progress',
                     return_value={'otjh': {'actual': 12.5, 'planned': 50, 'percent': 25}})
        self.replace('learner_api.employer_attendance._prepare_source', return_value=self.profile)
        self.replace('coach_api.bulk_register.register_rows', return_value={'248': self.live})
        self.replace('learner_api.attendance_assignments.assigned_module_ids', return_value=['M1'])
        self.replace('learner_api.dashboard_overview.delivery_timeline', return_value=('live', []))

    def replace(self, target, *args, **kwargs):
        return self.stack.enter_context(patch(target, *args, **kwargs))

    def mobile_response(self):
        return mobile.hours(RequestFactory().get('/learner_api/mobile/hours/', {'learnerId': 999}))

    def employer_response(self, section='all'):
        self.account = SimpleNamespace(role='employer', subject_id=7)
        return employer_portal.employer_dashboard_metrics(RequestFactory().get(
            '/learner_api/employer-portal/7/dashboard-metrics/', {'section': section}), employer_id=7)

    def assert_unavailable(self, response):
        self.assertEqual(response.status_code, 503)
        self.assertEqual(json.loads(response.content), ERROR)

    def test_mobile_available_full_response_matches_existing_home_contract(self):
        from learner_api.mobile_progress import measured_time
        for kind in ('commercial', 'apprenticeship'):
            with self.subTest(kind=kind):
                self.source.learner_type = kind
                original = overview_week.read_week(self.source, home_kind=kind)
                response = self.mobile_response()
                self.assertEqual(response.status_code, 200)
                self.assertEqual(json.loads(response.content), {
                    **original, 'source': 'lms', 'moduleId': 'M1',
                    'canonicalProgrammeOtjh': original['otjh'],
                    'mobileMeasuredTime': measured_time([], 'M1', now=NOW),
                })
                self.assertEqual(original['homeProgress']['lectures'], {'completed': 3, 'total': 4})
                self.assertEqual(original['otjh']['actual'], 12.5)

    def test_employer_available_exact_response_includes_kbc_and_lms_outcomes(self):
        response = self.employer_response()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content), {'asOf': '2026-12-12', 'learners': {'101': {
            'programme': {'completed': 1, 'total': 2, 'percent': 50, 'status': 'ready'},
            'otjh': {'actual': 12.5, 'planned': 50, 'percent': 25}, 'risk': 'on-track',
            'attendance': {'sessions': 4, 'present': 3, 'absent': 1, 'late': 1, 'attendanceRate': 75},
        }}})
        self.assertEqual(response['Cache-Control'], 'private, no-store')

    def test_unavailable_connect_timeout_and_statement_timeout_return_503_for_both(self):
        for error in (psycopg.OperationalError('synthetic offline'),
                      TimeoutError('synthetic connection timeout'),
                      psycopg.errors.QueryCanceled('synthetic statement timeout')):
            for endpoint in ('mobile', 'employer'):
                with self.subTest(endpoint=endpoint, error=type(error).__name__), \
                        patch('learner_api.attendance.psycopg.connect', side_effect=error):
                    self.account = SimpleNamespace(pk=1, role='learner', subject_type='learner',
                                                   subject_id=101, is_active=True)
                    response = self.mobile_response() if endpoint == 'mobile' else self.employer_response()
                    self.assert_unavailable(response)

    def test_missing_kbc_configuration_is_explicitly_unavailable(self):
        with patch.dict(os.environ, {'KBC_ATTENDANCE_DATABASE_URL': '', 'KBCDATABASE': ''}):
            self.assert_unavailable(self.mobile_response())
            self.assert_unavailable(self.employer_response())

    def test_mobile_without_programme_start_keeps_parity_and_skips_kbc_only_for_credits(self):
        from learner_api.mobile_progress import measured_time
        self.owner['start_date'] = None
        self.dates.return_value = (None, None, 'learner')
        home = overview_week.read_week(self.source, home_kind='commercial')
        original = {**home, 'source': 'lms', 'moduleId': 'M1',
                    'canonicalProgrammeOtjh': home['otjh'],
                    'mobileMeasuredTime': measured_time([], 'M1', now=NOW)}
        with patch('learner_api.attendance.fetch_kbc_attendance_rows',
                   side_effect=TimeoutError('must not read KBC')) as kbc:
            response = self.mobile_response()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content), original)
        self.assertIsNone(original['homeProgress']['lectures'])
        kbc.assert_not_called()
        component = {'componentId': 'C1', 'moduleId': 'M1', 'type': 'live_session', 'teamsOccurrenceId': 'occ-1'}
        full = attendance_lectures.lecture_register(self.source, learner_profile_id=248)
        canonical = attendance_lectures.lecture_register(self.source, learner_profile_id=248, credit_projection=True)
        self.assertEqual(project_live_credits([component], full), project_live_credits([component], canonical))
        self.assertEqual(project_live_credits([component], canonical)[0]['hours'], 2.5)

    def test_full_kbc_view_is_unchanged_and_scoped_to_aptem_identity(self):
        before = deepcopy(self.live)
        rows = attendance.kbc_attendance_rows(self.source)
        self.assertEqual(len(rows), 3)
        self.assertTrue(all(row['source'] == 'kbc-attendance' for row in rows))
        self.mobile_response()
        self.assertEqual(attendance.kbc_attendance_rows(self.source), rows)
        self.assertEqual(self.live, before)
        with patch.object(attendance, 'SOURCE_MODELS', {'commercial': self.source_model}):
            response = attendance.learner_attendance(RequestFactory().get(
                '/learner_api/attendance/commercial/101/', {'source': 'kbc'}),
                kind='commercial', learner_id=101)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content), {'attendance': attendance._summarize_attendance(rows)})
        with patch('learner_api.attendance.psycopg.connect', side_effect=TimeoutError('offline')):
            with self.assertRaises(TimeoutError):
                attendance.kbc_attendance_rows(self.source)

    def test_native_learner_has_no_external_dependency_and_empty_history_is_not_an_outage(self):
        self.source.aptem_id = None
        self.owner['aptem_id'] = None
        with patch('learner_api.attendance.psycopg.connect', side_effect=TimeoutError('not required')) as kbc:
            self.assertEqual(self.mobile_response().status_code, 200)
            self.assertEqual(self.employer_response().status_code, 200)
        kbc.assert_not_called()

    def test_unrelated_runtime_errors_are_not_hidden(self):
        with self.assertRaisesRegex(RuntimeError, 'programming error'):
            read_required_attendance(lambda: (_ for _ in ()).throw(RuntimeError('programming error')))

    def test_missing_delivery_history_is_also_explicitly_unavailable_for_all(self):
        with patch.object(employer_portal, '_overview_part', return_value={
                'attendance': None, 'attendanceUnavailable': 'delivery-history'}):
            self.assert_unavailable(self.employer_response())

    def test_existing_home_keeps_its_tolerant_response_without_the_mobile_flag(self):
        with patch('learner_api.attendance.psycopg.connect', side_effect=psycopg.OperationalError('offline')):
            result = overview_week.read_week(self.source, home_kind='commercial')
        self.assertIsNone(result['homeProgress']['lectures'])
        self.assertEqual(result['otjh']['actual'], 12.5)

    def test_permissions_deny_other_roles_and_employers_before_kbc(self):
        with patch('learner_api.attendance.fetch_kbc_attendance_rows', side_effect=AssertionError('unauthorized IO')) as kbc:
            self.account = None
            self.assertEqual(self.mobile_response().status_code, 401)
            self.account = SimpleNamespace(role='employer', subject_type='employer', subject_id=7)
            self.assertEqual(self.mobile_response().status_code, 403)
            response = employer_portal.employer_dashboard_metrics(RequestFactory().get(
                '/learner_api/employer-portal/8/dashboard-metrics/', {'section': 'all'}), employer_id=8)
            self.assertEqual(response.status_code, 404)
        kbc.assert_not_called()

    def test_non_all_employer_sections_keep_their_existing_dependency_boundary(self):
        with patch('learner_api.attendance.psycopg.connect', side_effect=TimeoutError('not needed')) as kbc:
            self.assertEqual(self.employer_response(section='programme').status_code, 200)
            self.assertEqual(self.employer_response(section='progress').status_code, 200)
            self.assertEqual(self.employer_response(section='status').status_code, 200)
        kbc.assert_not_called()

    def test_mobile_does_not_use_tolerant_home_caches_when_attendance_is_required(self):
        with override_settings(LEARNER_HOME_SHARED_READ_MODEL_ENABLED=True), \
                patch.dict(os.environ, {'LEARNER_RESPONSE_CACHE_SECONDS': '30'}), \
                patch('learner_api.response_cache.cache.get', side_effect=AssertionError('wrong response cache')), \
                patch('learner_api.read_model.get_learner_home', side_effect=AssertionError('wrong read model')), \
                patch('learner_api.attendance.psycopg.connect', side_effect=psycopg.OperationalError('offline')):
            self.assert_unavailable(self.mobile_response())
