"""Module activity regressions without application databases or live integrations.

Run from the repository root with backend/.venv/Scripts/python.exe
backend/scripts/check_module_activity.py --postgres. PostgreSQL uses an already
cached Docker image, a fresh container and a random loopback-only port. No image
downloads, application migrations, persistent volumes or production credentials.
"""
import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import unittest
from unittest.mock import patch
from uuid import uuid4


def docker(*args):
    return subprocess.run(['docker', *args], check=True, capture_output=True,
                          text=True, timeout=40).stdout.strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--postgres', action='store_true')
    parser.add_argument('--reading', action='store_true', help='Include reader ownership, migration and concurrency checks.')
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    container = None
    try:
        postgres = None
        if args.postgres:
            image = 'postgres:18-alpine'
            docker('image', 'inspect', image)
            name = 'lms-module-activity-' + uuid4().hex[:12]
            container = docker('run', '--detach', '--rm', '--pull=never', '--name', name,
                               '--label', 'lms.test=module-activity',
                               '--tmpfs', '/var/lib/postgresql',
                               '--env', 'POSTGRES_HOST_AUTH_METHOD=trust',
                               '--env', 'POSTGRES_DB=module_activity_test',
                               '--publish', '127.0.0.1::5432', image)
            info = json.loads(docker('inspect', container))[0]
            bindings = info['NetworkSettings']['Ports']['5432/tcp']
            if (info['Config']['Labels'].get('lms.test') != 'module-activity'
                    or len(bindings) != 1 or bindings[0]['HostIp'] != '127.0.0.1'):
                raise RuntimeError('Disposable PostgreSQL ownership/binding check failed.')
            postgres = dict(ENGINE='django.db.backends.postgresql', NAME='module_activity_test',
                            USER='postgres', HOST='127.0.0.1', PORT=bindings[0]['HostPort'],
                            CONN_MAX_AGE=0, OPTIONS={'connect_timeout': 2})
            import psycopg
            for attempt in range(30):
                try:
                    with psycopg.connect(host=postgres['HOST'], port=postgres['PORT'],
                                         user='postgres', dbname=postgres['NAME'], connect_timeout=2) as db:
                        identity = db.execute("SELECT current_database(), current_setting('neon.branch_id',true)").fetchone()
                        if identity != ('module_activity_test', None):
                            raise RuntimeError('Unexpected PostgreSQL database or tenant.')
                        expected = docker('exec', container, 'psql', '-U', 'postgres', '-d',
                                          'module_activity_test', '-Atc',
                                          'SELECT system_identifier FROM pg_control_system()')
                        if str(db.execute('SELECT system_identifier FROM pg_control_system()').fetchone()[0]) != expected:
                            raise RuntimeError('PostgreSQL connection escaped the owned container.')
                    break
                except psycopg.OperationalError:
                    if attempt == 29:
                        raise
                    time.sleep(0.5)

        os.environ['DJANGO_SETTINGS_MODULE'] = 'config.settings_sqlite_test'
        os.environ['CURRICULUM_WARM'] = '0'
        from django.conf import settings
        settings.DATABASES = {alias: dict(ENGINE='django.db.backends.sqlite3', NAME=':memory:')
                              for alias in set(settings.DATABASES) | {'default', 'enrolment'}}
        if postgres:
            settings.DATABASES['enrolment'] = postgres
            settings.OWNED_MODULE_TEST_DATABASE_ID = expected
        settings.CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
        settings.EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'
        connect = socket.socket.connect

        def loopback_only(sock, address):
            if isinstance(address, tuple) and address[0] in ('127.0.0.1', '::1'):
                return connect(sock, address)
            raise AssertionError('External connections are forbidden in module activity tests.')

        with patch.object(socket.socket, 'connect', loopback_only):
            import django
            django.setup()
            from django.db import connections
            try:
                suites = [
                    'curriculum_api.test_saved_module_activity',
                    'learner_api.test_my_learning_activity',
                    'learner_api.tests_my_learning_activity_schema',
                    'content_export.test_catalogue_summary_no_db',
                ]
                if args.reading:
                    if not postgres:
                        raise RuntimeError('Reading migration checks require the owned disposable PostgreSQL runner.')
                    suites += ['learner_api.tests_reading_workspace', 'learner_api.tests_reading_workspace_postgres',
                               'system_audit.tests_pages']
                suite = unittest.defaultTestLoader.loadTestsFromNames(suites)
                print('Database targets: SQLite :memory: and owned disposable PostgreSQL only.'
                      if postgres else 'Database targets: SQLite :memory: only.')
                result = unittest.TextTestRunner(verbosity=2).run(suite)
                return int(not result.wasSuccessful())
            finally:
                connections.close_all()
    finally:
        if container:
            docker('stop', '--time', '10', container)
            print('Stopped and removed the disposable PostgreSQL container.')


if __name__ == '__main__':
    raise SystemExit(main())
