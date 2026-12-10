"""Run FC-H03 against a new local cluster, never project DB credentials."""
import importlib
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import unittest
from unittest.mock import patch
from uuid import uuid4

import psycopg

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))


def main():
    initdb, pgctl = shutil.which('initdb'), shutil.which('pg_ctl')
    if not initdb or not pgctl:
        raise RuntimeError('Local PostgreSQL binaries required; no remote fallback')
    out = ROOT / '.local/fc-h03'
    cluster = out / ('postgresql_' + uuid4().hex[:12])
    cluster.mkdir(parents=True)
    data = (cluster / 'data').resolve()
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
    report = dict(live_database_connections=0, cluster=str(cluster), passed=False)
    started = False
    try:
        subprocess.run([initdb, '-D', str(data), '-U', 'postgres', '-A', 'trust', '--no-locale', '-E', 'UTF8'],
                       check=True, capture_output=True, creationflags=flags, timeout=60)
        with (cluster / 'startup.log').open('wb') as log:
            subprocess.run([pgctl, '-D', str(data), '-l', str(cluster / 'server.log'), '-o',
                            f'-h 127.0.0.1 -p {port}', '-w', 'start'], check=True,
                           stdout=log, stderr=log, creationflags=flags, timeout=45)
        started = True
        with psycopg.connect(host='127.0.0.1', port=port, user='postgres', dbname='postgres', autocommit=True) as c:
            directory, branch, version = c.execute("SELECT current_setting('data_directory'),current_setting('neon.branch_id',true),version()").fetchone()
            if Path(directory).resolve() != data or branch:
                raise RuntimeError('Unexpected test database identity')
            report.update(version=version, data_directory_verified=True, neon_branch_absent=True)
            c.execute('CREATE DATABASE free_course_credit_tests')
        from django.conf import settings
        from django.apps import AppConfig
        names = ['learner_api', 'coach_api', 'login']
        db = dict(ENGINE='django.db.backends.postgresql', NAME='free_course_credit_tests',
                  HOST='127.0.0.1', PORT=port, USER='postgres', PASSWORD='')
        settings.configure(INSTALLED_APPS=[AppConfig(n, importlib.import_module(n)) for n in names],
            DATABASES={n:dict(db) for n in ('default', 'enrolment')},
            USE_TZ=True, TIME_ZONE='Europe/London', SECRET_KEY='synthetic-credit-tests',
            CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}})
        from django.db.backends.base.base import BaseDatabaseWrapper
        original = BaseDatabaseWrapper.ensure_connection

        def local_only(connection):
            conf = connection.settings_dict
            if conf['HOST'] != '127.0.0.1' or int(conf['PORT']) != port or conf['NAME'] != db['NAME']:
                raise RuntimeError('Non-fixture database forbidden')
            return original(connection)

        def no_network(*args, **kwargs):
            raise RuntimeError('External Python network forbidden')

        with patch.object(BaseDatabaseWrapper, 'ensure_connection', local_only), patch.object(socket.socket, 'connect', no_network):
            import django
            django.setup()
            from learner_api import test_free_course_credits_postgresql as tests
            tests.CLUSTER_DIRECTORY = data
            result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromModule(tests))
            report.update(tests=result.testsRun, passed=result.wasSuccessful(),
                failures=[(t.id(), trace) for t, trace in result.failures],
                errors=[(t.id(), trace) for t, trace in result.errors], skipped=result.skipped)
            from django.db import connections
            connections.close_all()
    finally:
        if started:
            with (cluster / 'shutdown.log').open('wb') as log:
                subprocess.run([pgctl, '-D', str(data), '-m', 'fast', '-w', 'stop'], check=True,
                               stdout=log, stderr=log, creationflags=flags, timeout=45)
        report['cluster_stopped'] = not (data / 'postmaster.pid').exists()
        (cluster / 'result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
        (out / 'test-result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    return report['passed']


if __name__ == '__main__':
    raise SystemExit(not main())
