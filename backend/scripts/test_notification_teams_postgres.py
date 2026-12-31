"""Run the expanded notification-consumer Teams checks in isolated PostgreSQL.

Model-owned tables and existing curriculum test bootstrap helpers provide the
synthetic fixture schema; this is not a production migration test. Authentication
and application writes remain real. Only external transports are test doubles.
"""
import logging.config
import argparse
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import psycopg
from psycopg import sql

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
SUITES = [
    'curriculum_api.tests.ProgrammePermanentDeleteTests',
    'curriculum_api.tests.TeamsMultiDayRecurrenceTests',
    'curriculum_api.tests.TeamsAttendanceRosterTests',
    'curriculum_api.tests.CurriculumTeamsMeetingTests',
    'curriculum_api.tests.TeamsCalendarSyncVerdictTests',
    'coach_api.tests.CoachTimetableWindowTests',
    'coach_api.tests.CoachTimetableBookingConflictTests',
    'coach_api.tests.CoachMeetingArtifactTests',
    'coach_api.tests_calendar_race',
    'coach_api.tests_errors',
    'coach_api.tests_security',
    'learner_api.tests.TeamsAttendanceEligibilityTests',
    'learner_api.tests.TeamsAttendanceSyncTests',
]


def tests(port, directory, report=None, baseline=False):
    baseline_sources = {}
    if baseline:
        from notification_regression_baseline import install
        baseline_sources = install(BACKEND.parent)
    os.environ['DJANGO_SETTINGS_MODULE'] = 'config.settings_sqlite_test'
    os.environ['CURRICULUM_WARM'] = '0'
    os.environ['AZURE_MAIL_ENABLED'] = 'false'
    from django.conf import settings
    from django.db.backends.base.base import BaseDatabaseWrapper
    assert all(v['ENGINE']=='django.db.backends.sqlite3' for v in settings.DATABASES.values())
    config = dict(ENGINE='django.db.backends.postgresql',NAME='postgres',USER='postgres',
                  PASSWORD='',HOST='127.0.0.1',PORT=str(port),CONN_MAX_AGE=0)
    settings.DATABASES = {'default': dict(config), 'enrolment': dict(config)}
    settings.CACHES = {'default': {'BACKEND':'django.core.cache.backends.locmem.LocMemCache'}}
    settings.CURRICULUM_ALLOW_RUNTIME_SCHEMA_BOOTSTRAP = True
    original = BaseDatabaseWrapper.ensure_connection
    def ensure(connection):
        cfg = connection.settings_dict
        if (cfg['ENGINE'],cfg['HOST'],str(cfg['PORT']),cfg['NAME']) != (
                'django.db.backends.postgresql','127.0.0.1',str(port),'postgres'):
            raise AssertionError('Database outside the verified disposable cluster forbidden.')
        return original(connection)
    original_connect = socket.socket.connect
    def connect(sock, address):
        if not isinstance(address,tuple) or address[:2] != ('127.0.0.1',port):
            raise AssertionError('External network forbidden.')
        return original_connect(sock,address)
    with patch.object(logging.config,'dictConfig'), patch.object(BaseDatabaseWrapper,'ensure_connection',ensure):
        import django
        django.setup()
        with patch.object(socket.socket,'connect',connect):
            from django.apps import apps
            from django.db import connection, connections
            from django.test.utils import setup_test_environment, teardown_test_environment
            from django.db.migrations.loader import MigrationLoader
            # Prove the SQLite-test graph is internally consistent, without
            # applying PostgreSQL historical migrations to an empty fixture DB.
            MigrationLoader(None).graph.validate_consistency()
            selected = {m for m in apps.get_models() if m._meta.managed and not m._meta.proxy}
            selected.update(apps.get_app_config('login').get_models())
            from learner_api.models import StaffUser, Employer, EnrolmentUser
            selected.update({StaffUser, Employer, EnrolmentUser})
            pending = list(selected)
            while pending:
                model = pending.pop()
                for field in model._meta.local_fields:
                    related = getattr(getattr(field,'remote_field',None),'model',None)
                    if related and related not in selected and getattr(field,'db_constraint',True):
                        selected.add(related)
                        pending.append(related)
            with connection.cursor() as cursor:
                for namespace in {'curriculum','Learner','enrolment','login','chat','Coach'} | {
                        m._meta.db_table.split('"."')[0].strip('"') for m in selected if '"."' in m._meta.db_table}:
                    cursor.execute(sql.SQL('CREATE SCHEMA IF NOT EXISTS {}').format(sql.Identifier(namespace)))
            from curriculum_api import views
            # Placement ORM models intentionally expose only a subset of the
            # authoring columns. Provision their full fixture tables first.
            views.ensure_module_authoring_tables()
            views.ensure_live_sessions_table()
            views.ensure_live_session_tracking_tables()
            seen = set()
            with connection.schema_editor() as editor:
                for model in sorted(selected,key=lambda m:m._meta.label):
                    with connection.cursor() as cursor:
                        cursor.execute('SELECT to_regclass(%s)', [editor.quote_name(model._meta.db_table)])
                        exists = cursor.fetchone()[0]
                    if model._meta.db_table not in seen and not exists:
                        editor.create_model(model)
                        seen.add(model._meta.db_table)
            from ksb_calendar_test_fixture import install_calendar_fixture
            install_calendar_fixture(connection)
            # Existing deployment DDL is used only inside this verified empty
            # disposable cluster, never through an application connection.
            with connection.cursor() as cursor:
                cursor.execute("ALTER TABLE curriculum.programmes ADD COLUMN status text NOT NULL DEFAULT 'active', ADD COLUMN standard_ref text, ADD COLUMN standard_version text, ADD COLUMN updated_at timestamp")
                cursor.execute((BACKEND / 'curriculum_api/coach_workspace_identity.sql').read_text(encoding='utf-8'))
                for fixture in ('session_results_archive.sql', 'teams_calendar_create_claims.sql'):
                    cursor.execute((BACKEND / 'sql' / fixture).read_text(encoding='utf-8'))
            # The installed Staff_users.uuid has this database default. Django's
            # unmanaged model fixture does not emit it; match the verified schema
            # without changing the race suite or its assertions.
            with connection.cursor() as cursor:
                cursor.execute('ALTER TABLE enrolment."Staff_users" ALTER COLUMN uuid SET DEFAULT gen_random_uuid(), ALTER COLUMN "Created_at" SET DEFAULT CURRENT_TIMESTAMP, ALTER COLUMN "Updated_at" SET DEFAULT CURRENT_TIMESTAMP')
                # The canonical database permits NULL optional Review FKs.
                # Legacy CharFields do not express that installed DDL.
                from coach_api.models import CoachCalendarEvent
                cursor.execute(sql.SQL('ALTER TABLE {} ALTER COLUMN review_template_id DROP NOT NULL, ALTER COLUMN review_instance_id DROP NOT NULL').format(
                    sql.Identifier(CoachCalendarEvent._meta.db_table)))
            setup_test_environment()
            try:
                suite = unittest.defaultTestLoader.loadTestsFromNames(SUITES)
                assert suite.countTestCases() > 31
                result = unittest.TextTestRunner(verbosity=2).run(suite)
                print(f'COUNTS run={result.testsRun} failures={len(result.failures)} errors={len(result.errors)} skipped={len(result.skipped)}')
                if report:
                    Path(report).write_text(json.dumps({
                        'mode': 'notification-only reconstructed baseline' if baseline else 'candidate',
                        'head': subprocess.check_output(['git','rev-parse','HEAD'],cwd=BACKEND.parent).decode().strip(),
                        'baseline_sources': baseline_sources,
                        'tests': result.testsRun,
                        'failures': [{'test': case.id(), 'traceback': trace} for case,trace in result.failures],
                        'errors': [{'test': case.id(), 'traceback': trace} for case,trace in result.errors],
                        'skipped': [case.id() for case,_ in result.skipped],
                    },indent=2)+'\n',encoding='utf-8')
                return int(not result.wasSuccessful())
            finally:
                teardown_test_environment()
                connections.close_all()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--notification-baseline', action='store_true')
    parser.add_argument('--report')
    args = parser.parse_args()
    binaries=Path('C:/Program Files/PostgreSQL/18/bin')
    root=Path(tempfile.mkdtemp(prefix='lms_notification_teams_')).resolve()
    directory=root/'data'
    with socket.socket() as listener:
        listener.bind(('127.0.0.1',0))
        port=listener.getsockname()[1]
    def control(*args):
        with (root/'control.log').open('a') as log:
            return subprocess.run([str(binaries/'pg_ctl.exe'),'-D',str(directory),*args],
                stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,timeout=30).returncode
    started=False
    try:
        subprocess.run([str(binaries/'initdb.exe'),'-D',str(directory),'-U','postgres','--auth=trust',
                        '--encoding=UTF8','--no-locale'],check=True,capture_output=True,timeout=45)
        started=True
        if control('-l',str(root/'postgres.log'),'-o',f'-h 127.0.0.1 -p {port}','-w','-t','20','start'):
            raise RuntimeError('Isolated PostgreSQL startup failed.')
        with psycopg.connect(host='127.0.0.1',port=port,user='postgres',dbname='postgres') as db:
            host,actual_port,data,branch=db.execute("SELECT host(inet_server_addr()),inet_server_port(),current_setting('data_directory'),current_setting('neon.branch_id',true)").fetchone()
            assert host=='127.0.0.1' and actual_port==port and not branch and Path(data).resolve()==directory
            assert db.execute("SELECT count(*) FROM pg_namespace WHERE nspname='curriculum'").fetchone()[0]==0
        return tests(port,directory,args.report,args.notification_baseline)
    finally:
        if started and control('-m','fast','-w','-t','20','stop'):
            raise RuntimeError(f'Could not stop disposable cluster: {root}')
        print('Stopped isolated test artifacts:',root)


if __name__=='__main__':
    raise SystemExit(main())
