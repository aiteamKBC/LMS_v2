"""Run the messaging tests on a new, disposable local PostgreSQL cluster.

Never reads the application's database URLs and refuses every other connection.
From backend: .venv/Scripts/python.exe -m messaging.run_postgres_tests [TestClass[.test_name] ...]
Or name a module: messaging.test_realtime, messaging.test_safety, messaging.test_images, messaging.test_voices, learner_api.test_group_checks.
Each run has its own cluster, so separate classes can run at the same time.
"""
import argparse
import logging
import os
import shutil
import socket
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

USER = DATABASE = 'messaging_test'
LATEST = '0009_photos'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pg-bin', type=Path, default=Path('C:/Program Files/PostgreSQL/18/bin'))
    parser.add_argument('tests', nargs='*', help='Defaults to every messaging test.')
    args = parser.parse_args()
    # Git-ignored, and outside the application source.
    root = Path(__file__).resolve().parents[2] / '.local-runtime'
    directory = root / f'messaging-pg-{uuid4().hex[:12]}'
    directory.mkdir(parents=True)
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]

    def command(name, *arguments):
        # A log file, because a server started on Windows can hold a pipe open.
        log = root / f'{directory.name}-{name}.log'
        with log.open('w', encoding='utf-8') as output:
            done = subprocess.run([str(args.pg_bin / name), *map(str, arguments)], stdout=output,
                                  stderr=subprocess.STDOUT, timeout=90)
        if done.returncode:
            raise RuntimeError(f'{name} failed: {log.read_text(encoding="utf-8", errors="replace")}')

    command('initdb', '-D', directory, '-U', USER, '-A', 'trust', '--no-locale', '--encoding=UTF8')
    command('pg_ctl', '-D', directory, '-l', directory / 'server.log', '-o', f'-h 127.0.0.1 -p {port} -c fsync=off', '-w', 'start')
    try:
        import psycopg
        with psycopg.connect(host='127.0.0.1', port=port, user=USER, dbname='postgres', autocommit=True) as admin:
            actual = admin.execute("SELECT current_setting('data_directory')").fetchone()[0]
            if Path(actual).resolve() != directory.resolve():
                raise RuntimeError('Unexpected PostgreSQL server; refusing to write.')
            admin.execute(f'CREATE DATABASE {DATABASE}')
        return run(port, args.tests)
    finally:
        command('pg_ctl', '-D', directory, '-m', 'fast', '-w', 'stop')
        # Only this run's own cluster and logs.
        shutil.rmtree(directory, ignore_errors=True)
        for log in root.glob(f'{directory.name}-*.log'):
            log.unlink(missing_ok=True)


def run(port, tests):
    os.environ.update(DJANGO_SETTINGS_MODULE='config.settings_coaching_recordings_test', CURRICULUM_WARM='0')
    sys.argv = ['manage.py', 'test']
    from django.conf import settings
    config = dict(ENGINE='django.db.backends.postgresql', NAME=DATABASE, HOST='127.0.0.1', PORT=port, USER=USER,
                  PASSWORD='', CONN_MAX_AGE=0, DISABLE_SERVER_SIDE_CURSORS=True, OPTIONS={'connect_timeout': 5})
    # Both aliases and the real router, as deployed: people are read through 'enrolment'.
    settings.DATABASES = {'default': config, 'enrolment': dict(config)}
    settings.MIGRATION_MODULES = {}
    settings.MESSAGING_TEST_ISOLATED = True

    # Other apps' signal handlers warn about tables this small database does not have.
    logging.disable(logging.WARNING)

    import psycopg
    connect_database, connect_socket = psycopg.Connection.connect, socket.socket.connect

    def local_database(conninfo='', **kwargs):
        target = psycopg.conninfo.conninfo_to_dict(conninfo, **kwargs)
        if (target.get('host'), int(target.get('port', 0)), target.get('dbname')) != ('127.0.0.1', port, DATABASE):
            raise AssertionError('Unverified database target forbidden')
        return connect_database(conninfo, **kwargs)

    def local_socket(sock, address):
        if isinstance(address, tuple) and address[0] in ('127.0.0.1', '::1'):
            return connect_socket(sock, address)
        raise AssertionError('External network forbidden')

    with patch.object(psycopg.Connection, 'connect', side_effect=local_database), \
            patch.object(socket.socket, 'connect', local_socket), \
            patch.object(socket.socket, 'connect_ex', side_effect=AssertionError('External network forbidden')):
        import django
        django.setup()
        from django.db import connection, connections
        from django.db.migrations.executor import MigrationExecutor
        from django.test.utils import setup_test_environment
        from learner_api.models import EnrolmentUser, LearnerProfile, StaffUser
        from login.models import LoginAccount, LoginSession
        setup_test_environment()

        def tables():
            with connection.cursor() as cursor:
                cursor.execute("SELECT table_name FROM information_schema.tables WHERE table_schema='messaging'")
                return {row[0] for row in cursor.fetchall()}

        first = {'threads', 'messages', 'read_cursors', 'blocks', 'reports'}
        expected = first | {'attachments', 'reactions', 'photos'}
        for target, present in ((LATEST, expected), ('0001_initial', first), (None, set()), (LATEST, expected)):
            MigrationExecutor(connection).migrate([('messaging', target)])
            assert tables() == present, tables()
        print('PASS: migration applied, reversed and applied again.')
        with connection.cursor() as cursor:
            for schema in ('login', '"Learner"', 'enrolment', 'curriculum'):
                cursor.execute(f'CREATE SCHEMA {schema}')
            cursor.execute('''
                CREATE TABLE curriculum.programmes (programme_id text PRIMARY KEY, name text);
                CREATE TABLE curriculum.cohorts (cohort_id text PRIMARY KEY, cohort_name text, programme_id text,
                    programme_name text, deleted_at timestamptz);
                CREATE TABLE curriculum.groups (group_id varchar(128) PRIMARY KEY, group_name varchar(500),
                    cohort_id text, cohort_name text, programme_id text, programme_name text, deleted_at timestamptz)''')
        with connection.schema_editor() as editor:
            for model in (EnrolmentUser, LearnerProfile, StaffUser, LoginAccount, LoginSession):
                editor.create_model(model)
        try:
            suite = unittest.defaultTestLoader.loadTestsFromNames(
                [name if name.startswith(('learner_api.', 'messaging.')) else f'messaging.test_messaging.{name}' for name in tests]
                or ['messaging.test_messaging', 'messaging.test_images', 'messaging.test_voices', 'messaging.test_files', 'messaging.test_photos', 'messaging.test_realtime', 'messaging.test_safety', 'learner_api.test_group_checks'])
            result = unittest.TextTestRunner(verbosity=2).run(suite)
        finally:
            connections.close_all()
    return 0 if result.wasSuccessful() and result.testsRun else 1


if __name__ == '__main__':
    raise SystemExit(main())
