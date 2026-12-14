"""CODE-01: deny live DB/network IO; permit synthetic in-memory SQLite fixtures."""
import logging.config
import io
import json
import os
from pathlib import Path
import socket
import sqlite3
import sys
import traceback
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from config.safe_diagnostics import install_stream_redaction, redact
install_stream_redaction()
os.environ['DJANGO_SETTINGS_MODULE'] = 'config.settings_sqlite_test'
os.environ['CURRICULUM_WARM'] = '0'

real_sqlite_connect = sqlite3.connect

def memory_only(database, *args, **kwargs):
    if database != ':memory:':
        raise AssertionError('Only ephemeral in-memory SQLite fixtures permitted')
    return real_sqlite_connect(database, *args, **kwargs)

arguments = sys.argv[1:]
if '--names-file' in arguments:
    position = arguments.index('--names-file')
    names_file = Path(arguments[position + 1])
    del arguments[position:position + 2]
    arguments.extend(json.loads(names_file.read_text(encoding='utf-8-sig')))
load_only = '--load-only' in arguments
if load_only:
    arguments.remove('--load-only')
memory_fixtures = '--memory-fixtures' in arguments
if memory_fixtures:
    arguments.remove('--memory-fixtures')
report_path = None
if '--report' in arguments:
    position = arguments.index('--report')
    report_path = Path(arguments[position + 1])
    del arguments[position:position + 2]
from django.db.backends.base.base import BaseDatabaseWrapper
real_ensure_connection = BaseDatabaseWrapper.ensure_connection

def denied(*args, **kwargs):
    raise AssertionError('CODE-01: live database/network access forbidden')

def isolated_connection(connection):
    if (memory_fixtures and connection.settings_dict['ENGINE'] == 'django.db.backends.sqlite3'
            and connection.settings_dict['NAME'] == ':memory:'):
        return real_ensure_connection(connection)
    return denied()

real_socket_connect = socket.socket.connect

def local_socketpair_only(sock, address):
    caller = sys._getframe(1)
    if (caller.f_code.co_filename == socket.__file__
            and caller.f_code.co_name == '_fallback_socketpair'
            and isinstance(address, tuple) and address[0] == '127.0.0.1'):
        return real_socket_connect(sock, address)
    return denied()

with patch.object(BaseDatabaseWrapper, 'ensure_connection', isolated_connection), \
     patch.object(sqlite3, 'connect', memory_only), \
     patch.object(socket.socket, 'connect', local_socketpair_only), \
     patch.object(socket.socket, 'connect_ex', denied), \
     patch.object(socket, 'getaddrinfo', denied), \
     patch('psycopg.connect', denied), \
     patch('psycopg.Connection.connect', denied), \
     patch.object(logging.config, 'dictConfig'), \
     patch('django.core.management.commands.migrate.Command.handle', side_effect=AssertionError('Migrations prohibited')):
    from django.conf import settings
    settings.DEBUG = False
    settings.ALLOWED_HOSTS = ['testserver', 'localhost', '127.0.0.1']
    settings.CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
    if memory_fixtures:
        settings.DATABASES = {name: {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}
                              for name in ('default', 'enrolment')}
    from django.apps import AppConfig
    # Disable startup hooks; testing must not start application workers.
    configs = [AppConfig.create(name) for name in settings.INSTALLED_APPS if name != 'daphne']
    for config in configs:
        config.ready = lambda: None
    settings.INSTALLED_APPS = configs
    settings.MIGRATION_MODULES = {}
    import django
    django.setup()
    names = arguments or ['curriculum_api.meetings.tests.test_legacy_import_paths_no_db']
    if names:
        if load_only:
            discovered, errors = 0, []
            loader = unittest.TestLoader()
            for name in names:
                try:
                    discovered += loader.loadTestsFromName(name).countTestCases()
                except Exception:
                    errors.append(name + '\n' + traceback.format_exc())
            errors.extend(loader.errors)
            report = {'modules': names, 'tests_discovered': discovered, 'loading_errors': errors}
            if report_path:
                report_path.write_text(json.dumps(redact(report), indent=2), encoding='utf-8')
            print(json.dumps({'modules': len(names), 'tests_discovered': discovered, 'loading_errors': len(errors)}))
            raise SystemExit(bool(errors))
        suite = unittest.defaultTestLoader.loadTestsFromNames(names)
        stream = io.StringIO() if report_path else sys.stderr
        result = unittest.TextTestRunner(verbosity=1, stream=stream).run(suite)
        if report_path:
            report_path.parent.mkdir(parents=True, exist_ok=True)
            report = {'suites': names, 'tests_run': result.testsRun,
                'failures': [{'test': test.id(), 'traceback': trace} for test,trace in result.failures],
                'errors': [{'test': test.id(), 'traceback': trace} for test,trace in result.errors],
                'skipped': [(test.id(),reason) for test,reason in result.skipped]}
            report_path.write_text(json.dumps(redact(report),indent=2) + '\n',encoding='utf-8')
            print(json.dumps({'tests_run': result.testsRun, 'failures':len(result.failures),
                'errors':len(result.errors), 'skipped':len(result.skipped), 'report':str(report_path)}))
        raise SystemExit(not result.wasSuccessful())
