"""Rehearse DB-01B only in a newly initialized, attested local PostgreSQL.

--history is a read-only export of Dev django_migrations, never learner data.
Restoring that historical snapshot is not --fake or marking new migrations
applied: the pending target operations run through the real MigrationExecutor.
"""
import argparse
import ast
import importlib
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest

import psycopg

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--history', type=Path, required=True)
    parser.add_argument('--suite', choices=('rehearsal', 'chart', 'credits', 'reporting'), default='rehearsal')
    args = parser.parse_args()
    history = json.loads(args.history.read_text(encoding='utf-8'))
    if (history['branch_id'], history['database']) != ('br-raspy-sky-abvs8lq9', 'neondb'):
        raise RuntimeError('Wrong source history identity.')
    required = {'0041_coach_chart_input_cache', '0043_free_course_historical_review'}
    names = {name for app, name, _ in history['rows'] if app == 'learner_api'}
    if not required <= names or any(n.startswith(('0044_', '0045_', '0046_', '0047_')) for n in names):
        raise RuntimeError('History is not the reviewed pre-0044 snapshot.')
    bins = {n: shutil.which(n) for n in ('initdb', 'pg_ctl', 'pg_dump', 'pg_restore')}
    if not all(bins.values()):
        raise RuntimeError('Installed local PostgreSQL binaries required; no remote fallback.')
    root = Path(tempfile.mkdtemp(prefix='db01b_postgres_')).resolve()
    data = root / 'data'
    flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    started = False
    result = None
    try:
        subprocess.run([bins['initdb'], '-D', str(data), '-U', 'postgres', '-A', 'trust',
                        '--no-locale', '-E', 'UTF8'], check=True, capture_output=True,
                       creationflags=flags, timeout=60)
        with (root / 'control.log').open('wb') as log:
            started = True
            subprocess.run([bins['pg_ctl'], '-D', str(data), '-l', str(root / 'server.log'),
                            '-o', f'-h 127.0.0.1 -p {port}', '-w', 'start'], check=True,
                           stdout=log, stderr=log, creationflags=flags, timeout=45)
        with psycopg.connect(host='127.0.0.1', port=port, user='postgres', dbname='postgres', autocommit=True) as db:
            identity = db.execute("SELECT host(inet_server_addr()),inet_server_port(),"
                                  "current_setting('data_directory'),current_setting('neon.branch_id',true)").fetchone()
            if identity[:2] != ('127.0.0.1', port) or Path(identity[2]).resolve() != data or identity[3]:
                raise RuntimeError('Local cluster identity verification failed.')
            db.execute('CREATE DATABASE db01b_rehearsal')
        from django.conf import settings
        from django.apps import AppConfig
        tree = ast.parse((ROOT / 'backend/config/settings.py').read_text(encoding='utf-8'))
        names = next(ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
                     and any(isinstance(t, ast.Name) and t.id == 'INSTALLED_APPS' for t in n.targets))
        config = dict(ENGINE='django.db.backends.postgresql', NAME='db01b_rehearsal',
                      HOST='127.0.0.1', PORT=port, USER='postgres', PASSWORD='')
        settings.configure(SECRET_KEY='db01b-synthetic-only', USE_TZ=True, TIME_ZONE='Europe/London',
                           DATABASES={a: dict(config) for a in ('default', 'enrolment')},
                           DATABASE_ROUTERS=['learner_api.routers.EnrolmentRouter'],
                           INSTALLED_APPS=names,
                           CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}})
        app_configs = [AppConfig.create(n) for n in names]
        for app in app_configs:
            app.ready = lambda: None
        settings.INSTALLED_APPS = app_configs
        from django.db.backends.base.base import BaseDatabaseWrapper
        original = BaseDatabaseWrapper.ensure_connection
        def local_only(self):
            d = self.settings_dict
            if (d['HOST'], int(d['PORT']), d['NAME']) != ('127.0.0.1', port, 'db01b_rehearsal'):
                raise RuntimeError('Database escaped disposable rehearsal cluster.')
            return original(self)
        BaseDatabaseWrapper.ensure_connection = local_only
        import django
        django.setup()
        modules = {'rehearsal': 'learner_api.test_db01b_migrations_postgres',
                   'chart': 'coach_api.test_component_chart_owner_postgres',
                   'credits': 'learner_api.test_free_course_credits_postgresql',
                   'reporting': 'learner_api.test_overall_otjh_postgresql'}
        tests = importlib.import_module(modules[args.suite])
        tests.HISTORY, tests.CLUSTER, tests.ARTIFACTS, tests.BINARIES = history['rows'], data, root, bins
        tests.CLUSTER_DIRECTORY = data
        os.environ['LMS_ISOLATED_PG_DSN'] = f'postgresql://postgres@127.0.0.1:{port}/db01b_rehearsal'
        if args.suite == 'chart':
            suite = unittest.defaultTestLoader.loadTestsFromTestCase(tests.ComponentChartOwnerTests)
        else:
            suite = unittest.defaultTestLoader.loadTestsFromModule(tests)
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        from django.db import connections
        connections.close_all()
    finally:
        os.environ.pop('LMS_ISOLATED_PG_DSN', None)
        if started:
            with (root / 'control.log').open('ab') as log:
                subprocess.run([bins['pg_ctl'], '-D', str(data), '-m', 'fast', '-w', 'stop'],
                               check=True, stdout=log, stderr=log, creationflags=flags, timeout=45)
        report = {'suite': args.suite, 'cluster': str(root), 'stopped': not (data / 'postmaster.pid').exists(),
                  'tests': result.testsRun if result else 0,
                  'passed': result.wasSuccessful() if result else False,
                  'failures': [(t.id(), trace) for t, trace in result.failures] if result else [],
                  'errors': [(t.id(), trace) for t, trace in result.errors] if result else []}
        (root / 'result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
        print('Rehearsal result:', root / 'result.json', 'stopped=', report['stopped'])
    return 0 if result and result.wasSuccessful() and not result.skipped else 1


if __name__ == '__main__':
    raise SystemExit(main())
