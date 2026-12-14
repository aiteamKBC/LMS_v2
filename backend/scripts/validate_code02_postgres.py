"""Explicit local fixture runner. Never runs Django migrations or targets live DBs."""
import argparse
import copy
import json
import logging.config
import os
import re
from pathlib import Path
import socket
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from config.safe_diagnostics import install_stream_redaction, redact
install_stream_redaction()
import psycopg
from psycopg import sql

parser = argparse.ArgumentParser()
parser.add_argument('--directory', type=Path, required=True)
parser.add_argument('--port', type=int, required=True)
parser.add_argument('--database', required=True)
parser.add_argument('--report', type=Path, required=True)
parser.add_argument('--recording-fixtures', action='store_true')
parser.add_argument('--canonical-fixtures', action='store_true')
parser.add_argument('suites', nargs='+')
args = parser.parse_args()
directory = args.directory.resolve(strict=True)
expected = Path(__file__).resolve().parents[2] / '.local' / 'code02-postgres-20261213'
if directory != expected.resolve() or not args.database.startswith(('lms_gate_coaches_code02', 'test_lms_gate_code02')):
    raise RuntimeError('Only the CODE-02-owned disposable cluster/database is permitted')
config = dict(host='127.0.0.1', port=args.port, user='code02', dbname='postgres', connect_timeout=5)
with psycopg.connect(**config, autocommit=True) as admin:
    row = admin.execute("SELECT host(inet_server_addr()),inet_server_port(),current_setting('data_directory'),current_setting('neon.branch_id',true)").fetchone()
    if row[:2] != ('127.0.0.1', args.port) or Path(row[2]).resolve() != directory or row[3]:
        raise RuntimeError('Actual server identity does not match isolated cluster')
    if admin.execute('SELECT 1 FROM pg_database WHERE datname=%s', [args.database]).fetchone():
        raise RuntimeError('Use a fresh test database; existing data will not be overwritten')
    admin.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(args.database)))

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.update(DJANGO_SETTINGS_MODULE='config.settings_coaching_recordings_test', CURRICULUM_WARM='0')
from django.conf import settings
settings.DEBUG = False
settings.ALLOWED_HOSTS = ['testserver', 'localhost', '127.0.0.1']
database = dict(ENGINE='django.db.backends.postgresql', NAME=args.database, HOST='127.0.0.1',
                PORT=args.port, USER='code02', PASSWORD='', CONN_MAX_AGE=0, OPTIONS={'connect_timeout': 5})
settings.DATABASES = {'default': database, 'enrolment': copy.deepcopy(database)}
settings.CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
from django.apps import AppConfig
configs = [AppConfig.create(name) for name in settings.INSTALLED_APPS if name != 'daphne']
for app in configs:
    app.ready = lambda: None
settings.INSTALLED_APPS = configs

real_connect = psycopg.Connection.connect
def local_database(conninfo='', **kwargs):
    params = psycopg.conninfo.conninfo_to_dict(conninfo, **kwargs)
    if (params.get('host') != '127.0.0.1' or int(params.get('port', 0)) != args.port
            or params.get('dbname') != args.database or params.get('user') != 'code02'):
        raise AssertionError('Database outside the verified fixture target forbidden')
    return real_connect(conninfo, **kwargs)

real_socket = socket.socket.connect
def local_socket(sock, address):
    frame = sys._getframe(1)
    socketpair = (frame.f_code.co_filename == socket.__file__
                  and frame.f_code.co_name == '_fallback_socketpair'
                  and isinstance(address, tuple) and address[0] == '127.0.0.1')
    if not socketpair and (not isinstance(address, tuple) or address[:2] != ('127.0.0.1', args.port)):
        raise AssertionError('External network forbidden')
    return real_socket(sock, address)

with patch('psycopg.connect', local_database), patch.object(psycopg.Connection, 'connect', staticmethod(local_database)), \
     patch.object(socket.socket, 'connect', local_socket), \
     patch.object(socket.socket, 'connect_ex', side_effect=AssertionError('External network forbidden')), \
     patch.object(logging.config, 'dictConfig'), \
     patch('django.core.management.commands.migrate.Command.handle', side_effect=AssertionError('Migrations prohibited')):
    import django
    django.setup()
    from django.apps import apps
    from django.db import connection, connections
    if args.canonical_fixtures:
        # Explicit synthetic current-model storage; no migration loader or
        # applied-history records. Include unmanaged identity/FK parents.
        from learner_api.models import Employer, EnrolmentUser, LearnerProfile, LearnerProgressEntry, LearnerQuizAnswer, StaffUser, PlacementCoach
        roots = [Employer, EnrolmentUser, LearnerProfile, LearnerProgressEntry, LearnerQuizAnswer, StaffUser, PlacementCoach]
        roots.extend(model for model in apps.get_models() if model._meta.managed or model._meta.app_label == 'login')
        parents = {}
        def collect(model):
            if model in parents:
                return
            parents[model] = None
            for field in model._meta.local_fields:
                if field.is_relation and field.remote_field:
                    collect(field.remote_field.model)
        for model in roots:
            collect(model)
        from curriculum_api.catalogue.tests.study_weeks_fixture import schema_statements
        connection._verified_merge_fixture = True
        with connection.cursor() as cursor:
            for schema in {'curriculum', 'Learner', 'enrolment', 'Coach'} | {
                    model._meta.db_table.split('"."')[0].strip('"')
                    for model in parents if '"."' in model._meta.db_table}:
                cursor.execute(sql.SQL('CREATE SCHEMA IF NOT EXISTS {}').format(sql.Identifier(schema)))
            for statement in schema_statements():
                if re.match(r'CREATE SCHEMA', statement, re.I) or re.search(r'CREATE TABLE (?:"Learner"\.|login\.|enrolment\.)', statement, re.I):
                    continue
                cursor.execute(statement)
            cursor.execute("SELECT table_schema,table_name FROM information_schema.tables")
            existing = {f'{schema}\".\"{table}' if schema != 'public' else table for schema, table in cursor.fetchall()}
        with connection.schema_editor() as editor:
            for model in parents:
                table = model._meta.db_table.strip('"')
                if table not in existing:
                    editor.create_model(model)
                    existing.add(table)
        # Reproduce the existing canonical staff-to-Coach trigger in the empty
        # fixture database. No migration history is read or written.
        identity_sql = Path(__file__).resolve().parents[1] / 'curriculum_api' / 'coach_workspace_identity.sql'
        with connection.cursor() as cursor:
            cursor.execute(identity_sql.read_text(encoding='utf-8'))
            cursor.execute((Path(__file__).resolve().parents[1] / 'sql' / 'session_results_archive.sql').read_text(encoding='utf-8-sig'))
            cursor.execute("""INSERT INTO curriculum.calendar_countries VALUES
                ('GB','England',true,'{Saturday,Sunday}'),
                ('SA','Saudi Arabia',true,'{Friday,Saturday}'),
                ('US','United States',true,'{Saturday,Sunday}')""")
    if args.recording_fixtures:
        # Current model fixtures only; no MigrationExecutor or syncdb.
        roots = [model for model in apps.get_models() if model._meta.app_label in
                 ('auth', 'contenttypes', 'sessions')]
        from curriculum_api.models import CurriculumVideoImport
        from coach_api.models import CoachingRecordingJob
        roots.extend((CurriculumVideoImport, CoachingRecordingJob))
        with connection.cursor() as cursor:
            cursor.execute('CREATE SCHEMA curriculum')
        with connection.schema_editor() as editor:
            for model in roots:
                editor.create_model(model)
    result = unittest.TextTestRunner(verbosity=1, stream=sys.stdout).run(unittest.defaultTestLoader.loadTestsFromNames(args.suites))
    connections.close_all()
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(redact({'database': args.database, 'port': args.port,
        'migrations_executed': 0, 'suites': args.suites, 'tests_run': result.testsRun,
        'failures': [{'test': t.id(), 'traceback': e} for t, e in result.failures],
        'errors': [{'test': t.id(), 'traceback': e} for t, e in result.errors],
        'skipped': [(t.id(), reason) for t, reason in result.skipped]}), indent=2), encoding='utf-8')
    raise SystemExit(not result.wasSuccessful())
