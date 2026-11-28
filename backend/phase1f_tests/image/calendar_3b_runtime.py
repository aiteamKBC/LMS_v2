"""Reviewed synthetic calendar tests. No host settings, migrations or providers."""
import importlib
import json
import os
from pathlib import Path
import socket
import sys
import unittest
import time

sys.path.insert(0, '/tmp/phase1f/backend')
assert [name for _, name in socket.if_nameindex()] == ['lo']
assert len(Path('/proc/net/route').read_text().splitlines()) == 1
assert not any(key in os.environ for key in ('NEW_ENDPOINT_URL', 'DATABASE_URL', 'DJANGO_SETTINGS_MODULE'))

manifest = json.loads(Path('/tmp/phase1f/calendar_3a_regression_manifest.json').read_text())
selected = [g for g in manifest['groups'] if g['key'] in sys.argv[1:]]
assert len(selected) == len(sys.argv[1:]) and selected
assert len({g['mode'] for g in selected}) == 1
mode = selected[0]['mode']

# Historical AST fixtures replace sys.modules; give each group its own process.
if len(selected) > 1 and any(g.get('process_isolation') for g in selected):
    import subprocess
    codes = [subprocess.run([sys.executable, '-B', __file__, group['key']]).returncode for group in selected]
    raise SystemExit(int(any(codes)))


def run_selected():
    failures = False
    for group in selected:
        loader = unittest.TestLoader()
        module = importlib.import_module(group['module'])
        names = [name.removeprefix(group['module'] + '.') for name in group['test_ids']]
        suite = loader.loadTestsFromNames(names, module)
        def flatten(items):
            for item in items:
                if isinstance(item, unittest.TestSuite):
                    yield from flatten(item)
                else:
                    yield item
        assert not loader.errors, loader.errors
        assert [test.id() for test in flatten(suite)] == group['test_ids']
        records = []
        class RecordedResult(unittest.TextTestResult):
            def startTest(self, test):
                self.started = time.perf_counter()
                self.subtest_failed = False
                self.subtest_diagnostics = []
                super().startTest(test)
            def addSubTest(self, test, subtest, err):
                self.subtest_failed |= err is not None
                if err is not None:
                    self.subtest_diagnostics.append(self._exc_info_to_string(err, subtest)[-10000:])
                super().addSubTest(test, subtest, err)
            def stopTest(self, test):
                if self.subtest_failed and not any(r['id'] == test.id() for r in records):
                    self.record(test, 'FAIL')
                    records[-1]['diagnostic'] = self.subtest_diagnostics
                super().stopTest(test)
            def record(self, test, status):
                records.append(dict(id=test.id(), status=status,
                                    duration_seconds=round(time.perf_counter()-getattr(self, 'started', started), 6)))
            def addSuccess(self, test):
                self.record(test, 'PASS')
                super().addSuccess(test)
            def addFailure(self, test, err):
                self.record(test, 'FAIL')
                records[-1]['diagnostic'] = self._exc_info_to_string(err, test)[-10000:]
                super().addFailure(test, err)
            def addError(self, test, err):
                self.record(test, 'ERROR')
                records[-1]['diagnostic'] = self._exc_info_to_string(err, test)[-10000:]
                super().addError(test, err)
            def addSkip(self, test, reason):
                self.record(test, 'SKIPPED')
                super().addSkip(test, reason)
        started = time.perf_counter()
        result = unittest.TextTestRunner(verbosity=2, resultclass=RecordedResult).run(suite)
        failures |= not result.wasSuccessful() or bool(result.skipped)
        print('CALENDAR_GROUP_RESULT ' + json.dumps(dict(group=group['key'],
            run=result.testsRun, failures=len(result.failures), errors=len(result.errors),
            skipped=len(result.skipped), duration_seconds=round(time.perf_counter()-started, 6),
            cases=records)), flush=True)
    return int(failures)


if mode == 'standalone':
    def deny_network(event, args):
        if event in ('socket.connect', 'socket.getaddrinfo'):
            raise AssertionError('Standalone tests forbid network')
    sys.addaudithook(deny_network)
    outcome = run_selected()
    assert not {'django', 'psycopg', 'psycopg2', 'requests', 'redis'} & set(sys.modules)
    raise SystemExit(outcome)

import psycopg
from psycopg.conninfo import conninfo_to_dict


def guard(connect, parse):
    def isolated(dsn='', *args, **kwargs):
        assert mode == 'postgresql', 'DB-free process forbids direct connections'
        params = {**parse(dsn or ''), **kwargs}
        assert params.get('host') == '127.0.0.1', 'Non-disposable host rejected'
        assert str(params.get('port', '5432')) == '5432', 'Unexpected port rejected'
        assert params.get('dbname') == 'phase1f' and params.get('user') == 'postgres', 'Unexpected identity rejected'
        return connect(dsn, *args, **kwargs)
    return isolated


psycopg.connect = guard(psycopg.connect, conninfo_to_dict)
psycopg.Connection.connect = staticmethod(guard(psycopg.Connection.connect, conninfo_to_dict))
try:
    import psycopg2
    from psycopg2.extensions import parse_dsn
except ImportError:
    print('psycopg2 unavailable; no alternate driver', flush=True)
else:
    psycopg2.connect = guard(psycopg2.connect, parse_dsn)


def network_guard(event, args):
    if event == 'socket.connect':
        address = args[1]
        assert mode == 'postgresql' and isinstance(address, tuple) and address[:2] == ('127.0.0.1', 5432), 'External transport rejected'


sys.addaudithook(network_guard)
from django.apps import AppConfig
from django.conf import settings
db = dict(ENGINE='django.db.backends.postgresql', HOST='127.0.0.1', PORT='5432', NAME='phase1f',
          USER='postgres', PASSWORD='phase1f-synthetic', CONN_MAX_AGE=0,
          OPTIONS={'connect_timeout': 5, 'options': '-c statement_timeout=5000'})
if mode == 'db-free':
    db = dict(ENGINE='django.db.backends.dummy')
settings.configure(SECRET_KEY='synthetic-calendar-3a', USE_TZ=True, DEBUG=False,
    INSTALLED_APPS=[AppConfig(n, importlib.import_module(n)) for n in ('learner_api', 'curriculum_api', 'login', 'read_models', 'coach_api')],
    DATABASES={name: dict(db) for name in ('default', 'enrolment', 'audit', 'audit_clone', 'kbc_attendance', 'assistant_conversations')},
    CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}},
    DATABASE_ROUTERS=['learner_api.routers.EnrolmentRouter'], ROOT_URLCONF=__name__, ALLOWED_HOSTS=['testserver'],
    DEFAULT_AUTO_FIELD='django.db.models.BigAutoField', MIDDLEWARE=[],
    CURRICULUM_ALLOW_RUNTIME_SCHEMA_BOOTSTRAP=False, READ_MODEL_OUTBOX_ENABLED=False)
import django
django.setup()
from django.db import connections
from django.db.migrations.executor import MigrationExecutor


def forbidden(*args, **kwargs):
    raise AssertionError('Migrations and external providers are forbidden')


MigrationExecutor.migrate = forbidden
import requests
requests.sessions.Session.request = forbidden
urlpatterns = []
print('Six aliases explicitly configured; installed direct drivers guarded; no migrations/provider transports', flush=True)

try:
    outcome = run_selected()
finally:
    connections.close_all()
raise SystemExit(outcome)
