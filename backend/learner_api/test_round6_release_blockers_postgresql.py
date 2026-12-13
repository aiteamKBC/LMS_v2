"""Round 6 N1/N7 regressions on the guarded disposable PostgreSQL runner."""
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import skipUnless
from unittest.mock import MagicMock, patch

from django.conf import settings
from django.db import connections
from django.test import RequestFactory, TransactionTestCase

from . import employer_portal, lecture_progress
from .models import LearnerProfile


@skipUnless(settings.USE_DISPOSABLE_POSTGRES_TEST, 'requires disposable PostgreSQL')
class Round6ReleaseBlockersPostgreSQLTests(TransactionTestCase):
    databases = {'default', 'enrolment'}

    profile_id = 960701
    learner_id = 960702
    programme_id = 'round6-active-programme'
    module_ids = ('round6-active-module', 'round6-inactive-component-module',
                  'round6-inactive-week-module', 'round6-inactive-programme-module')

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        connection = connections['enrolment']
        config = connection.settings_dict
        if (connection.vendor != 'postgresql'
                or str(config.get('HOST') or '').lower() not in {'127.0.0.1', 'localhost'}
                or not str(config.get('NAME') or '').startswith('test_')):
            raise RuntimeError('Round 6 PostgreSQL tests require a loopback test_-prefixed database.')
        with connection.cursor() as cursor:
            cursor.execute('CREATE SCHEMA IF NOT EXISTS curriculum')
            cursor.execute('''CREATE TABLE IF NOT EXISTS curriculum.programmes (
                programme_id varchar(255) PRIMARY KEY, name text NOT NULL, status text
            )''')
            # PlacementProgramme's minimal unmanaged fixture omits this current
            # authoring column when the table was provisioned by another suite.
            cursor.execute('ALTER TABLE curriculum.programmes ADD COLUMN IF NOT EXISTS status text')
            cursor.execute('''CREATE TABLE IF NOT EXISTS curriculum.modules (
                module_catalogue_id varchar(255) PRIMARY KEY,
                programme_id varchar(255), status text
            )''')
            cursor.execute('''CREATE TABLE IF NOT EXISTS curriculum.weeks (
                id varchar(255) PRIMARY KEY,
                module_catalogue_id varchar(255), status text
            )''')
            cursor.execute('''CREATE TABLE IF NOT EXISTS curriculum.components (
                id varchar(255) PRIMARY KEY,
                module_catalogue_id varchar(255), week_id varchar(255),
                type text, settings_json jsonb, status text, display_order integer
            )''')

    def setUp(self):
        self.connection = connections['enrolment']
        with self.connection.cursor() as cursor:
            cursor.execute('DELETE FROM "Learner".learners WHERE id=%s', [self.profile_id])
            cursor.executemany(
                '''INSERT INTO curriculum.programmes(programme_id,name,status)
                   VALUES (%s,%s,%s) ON CONFLICT (programme_id) DO UPDATE
                   SET name=excluded.name,status=excluded.status''',
                [(self.programme_id, 'Project Controls Professional', 'active'),
                 ('round6-inactive-programme', 'Inactive programme', 'inactive')],
            )
            cursor.executemany(
                '''INSERT INTO curriculum.modules(module_catalogue_id,programme_id,status,title)
                   VALUES (%s,%s,%s,'Synthetic module') ON CONFLICT (module_catalogue_id) DO UPDATE
                   SET programme_id=excluded.programme_id,status=excluded.status''',
                [(self.module_ids[0], self.programme_id, 'active'),
                 (self.module_ids[1], self.programme_id, 'active'),
                 (self.module_ids[2], self.programme_id, 'active'),
                 (self.module_ids[3], 'round6-inactive-programme', 'active')],
            )
            cursor.executemany(
                '''INSERT INTO curriculum.weeks(id,module_catalogue_id,status,title)
                   VALUES (%s,%s,%s,'Synthetic week') ON CONFLICT (id) DO UPDATE
                   SET module_catalogue_id=excluded.module_catalogue_id,status=excluded.status''',
                [('round6-active-week', self.module_ids[0], 'active'),
                 ('round6-component-week', self.module_ids[1], 'active'),
                 ('round6-inactive-week', self.module_ids[2], 'inactive'),
                 ('round6-programme-week', self.module_ids[3], 'active')],
            )
            cursor.executemany(
                '''INSERT INTO curriculum.components
                   (id,module_catalogue_id,week_id,type,settings_json,status,display_order,title)
                   VALUES (%s,%s,%s,'live_session',%s::jsonb,%s,1,'Synthetic session')
                   ON CONFLICT (id) DO UPDATE SET module_catalogue_id=excluded.module_catalogue_id,
                   week_id=excluded.week_id,settings_json=excluded.settings_json,status=excluded.status''',
                [('round6-active-component', self.module_ids[0], 'round6-active-week', '{}', 'active'),
                 ('round6-inactive-component', self.module_ids[1], 'round6-component-week', '{}', 'inactive'),
                 ('round6-inactive-week-component', self.module_ids[2], 'round6-inactive-week', '{}', 'active'),
                 ('round6-inactive-programme-component', self.module_ids[3], 'round6-programme-week', '{}', 'active')],
            )
        LearnerProfile.objects.using('enrolment').create(
            id=self.profile_id,
            enrolment_id=self.learner_id,
            full_name='Round 6 Learner',
            email='round6-learner@example.test',
            lifecycle_status='active',
            learner_type='apprenticeship',
            programme_id=self.programme_id,
            otjh_status='On track',
        )

    def tearDown(self):
        with self.connection.cursor() as cursor:
            # Raw cleanup avoids following unrelated unmanaged reverse relations
            # that this deliberately minimal fixture does not provision.
            cursor.execute('DELETE FROM "Learner".learners WHERE id=%s', [self.profile_id])
            cursor.execute('DELETE FROM curriculum.components WHERE id LIKE %s', ['round6-%'])
            cursor.execute('DELETE FROM curriculum.weeks WHERE id LIKE %s', ['round6-%'])
            cursor.execute('DELETE FROM curriculum.modules WHERE module_catalogue_id LIKE %s', ['round6-%'])
            cursor.execute('DELETE FROM curriculum.programmes WHERE programme_id LIKE %s', ['round6-%'])
        super().tearDown()

    def test_n1_home_and_dashboard_use_the_actual_profile_model(self):
        learner = SimpleNamespace(
            pk=self.learner_id, email='round6-learner@example.test', aptem_id=None,
            learner_type='apprenticeship',
        )
        model = MagicMock()
        model.all_learners.filter.return_value.only.return_value = [learner]
        account = SimpleNamespace(role='employer', subject_id=7)

        def cards(_employer_id):
            rows = [{'id': str(self.learner_id), 'outstandingCount': 0}]
            employer_portal._attach_learner_otjh_progress(rows, [learner])
            return rows

        with patch('login.permissions.authenticate_request', return_value=account), \
                patch.object(employer_portal, '_employer_or_404',
                             return_value=(SimpleNamespace(pk=7), None)), \
                patch.object(employer_portal, 'to_employer_row', return_value={'id': '7'}), \
                patch.object(employer_portal, 'SOURCE_MODELS', {'apprenticeship': model}), \
                patch.object(employer_portal, '_learner_cards', side_effect=cards), \
                patch('learner_api.canonical_learning.metrics_bulk',
                      return_value={self.learner_id: {'otjh': {'actual': 10, 'planned': 100}}}), \
                patch('learner_api.dashboard_metrics.coach_otjh_target_to_date', return_value=10):
            home = employer_portal.employer_portal(
                RequestFactory().get('/learner_api/employer-portal/7/'), employer_id=7,
            )
            dashboard = employer_portal.employer_dashboard_metrics(
                RequestFactory().get('/learner_api/employer-portal/7/dashboard-metrics/',
                                     {'section': 'status'}),
                employer_id=7,
            )

        self.assertEqual(home.status_code, 200)
        self.assertEqual(dashboard.status_code, 200)
        home_row = json.loads(home.content)['learners'][0]
        dashboard_row = json.loads(dashboard.content)['learners'][str(self.learner_id)]
        self.assertEqual(home_row['otjhProgress']['percent'], 10)
        self.assertEqual(dashboard_row['risk'], 'on-track')

    def test_n7_lecture_progress_reads_only_active_curriculum(self):
        classifications = lecture_progress.read_classifications(list(self.module_ids))
        self.assertEqual([row['id'] for row in classifications], ['round6-active-component'])

        now = datetime(2026, 12, 7, 10, tzinfo=timezone.utc)
        start = now - timedelta(days=2)
        row = {
            'session_id': 'round6-session', 'source': 'microsoft-teams',
            'module_catalogue_id': self.module_ids[0], 'module_title': 'Round 6 module',
            'learner_id': self.learner_id, 'learner_email': 'round6-learner@example.test',
            'session_date': start.date(), 'session_start_time': start.time(),
            'session_end_time': (start + timedelta(hours=1)).time(),
            'scheduled_start': start, 'scheduled_end': start + timedelta(hours=1),
            'attendance_status': 'present', 'updated_at': None,
        }
        source = SimpleNamespace(id=self.learner_id, email='round6-learner@example.test')
        model = MagicMock()
        model.all_learners.filter.return_value.only.return_value.first.return_value = source
        account = SimpleNamespace(role='learner', subject_id=self.learner_id)
        with patch('login.permissions._auth_gate_enabled', return_value=True), \
                patch('login.permissions.authenticate_request', return_value=account), \
                patch.dict(lecture_progress.SOURCE_MODELS, {'commercial': model}), \
                patch.object(lecture_progress, 'lecture_register', return_value=[row]), \
                patch.object(lecture_progress, 'read_assigned_modules',
                             return_value=[{'id': self.module_ids[0], 'title': 'Round 6 module'}]), \
                patch.object(lecture_progress, 'delivery_timeline', return_value=('live', [])), \
                patch.object(lecture_progress, 'project_live_attendance', return_value=[row]), \
                patch.object(lecture_progress.timezone, 'now', return_value=now), \
                patch('learner_api.catchup_outcomes.sync_catchup_outcomes'):
            response = lecture_progress.lecture_progress(
                RequestFactory().get(
                    f'/learner_api/attendance/commercial/{self.learner_id}/progress/'
                ),
                kind='commercial', learner_id=self.learner_id,
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content)['programme']['attended'], 1)
