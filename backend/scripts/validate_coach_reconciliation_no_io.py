"""DB-03 offline checks. Every database connection and network call is denied."""
import logging.config
import importlib.abc
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import socket
import sqlite3
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ['DJANGO_SETTINGS_MODULE'] = 'config.settings_sqlite_test'
os.environ['CURRICULUM_WARM'] = '0'

arguments = sys.argv[1:]
report_path = None
if '--report' in arguments:
    position = arguments.index('--report')
    report_path = Path(arguments[position + 1])
    del arguments[position:position + 2]
proposed_models = '--proposed-models' in arguments
if proposed_models:
    arguments.remove('--proposed-models')
    class ProposalFinder(importlib.abc.MetaPathFinder):
        def find_spec(self, fullname, path, target=None):
            if fullname != 'coach_api.models':
                return None
            model_path = Path(__file__).resolve().parents[1] / 'coach_api' / 'models.py'
            class ProposalLoader(importlib.machinery.SourceFileLoader):
                def get_code(self, fullname):
                    from coach_api.reconciliation_db03.plan import proposed_models_source
                    return compile(proposed_models_source(model_path.read_text(encoding='utf-8')), str(model_path), 'exec')
            return importlib.util.spec_from_loader(fullname, ProposalLoader(fullname, str(model_path)))
    sys.meta_path.insert(0, ProposalFinder())

from django.db.backends.base.base import BaseDatabaseWrapper

def denied(*args, **kwargs):
    raise AssertionError('DB-03: database/network access forbidden')

with patch.object(BaseDatabaseWrapper, 'ensure_connection', denied), \
     patch.object(sqlite3, 'connect', denied), \
     patch.object(socket.socket, 'connect', denied), \
     patch.object(socket.socket, 'connect_ex', denied), \
     patch.object(socket, 'getaddrinfo', denied), \
     patch('psycopg.connect', denied), \
     patch('psycopg.Connection.connect', denied), \
     patch.object(logging.config, 'dictConfig'):
    from django.conf import settings
    from django.apps import AppConfig
    # Disable startup hooks; testing must not start application workers.
    configs = [AppConfig.create(name) for name in settings.INSTALLED_APPS if name != 'daphne']
    for config in configs:
        config.ready = lambda: None
    settings.INSTALLED_APPS = configs
    settings.MIGRATION_MODULES = {}
    import django
    django.setup()
    names = arguments or ['coach_api.reconciliation_db03.tests']
    if names == ['--prepare']:
        from coach_api.reconciliation_db03.prepare import prepare
        prepare()
    else:
        stream = io.StringIO() if report_path else sys.stderr
        result = unittest.TextTestRunner(verbosity=1, stream=stream).run(unittest.defaultTestLoader.loadTestsFromNames(names))
        if report_path:
            report = {'proposed_models': proposed_models, 'suites': names, 'tests_run': result.testsRun,
                'failures': [{'test': test.id(), 'traceback': trace} for test,trace in result.failures],
                'errors': [{'test': test.id(), 'traceback': trace} for test,trace in result.errors],
                'skipped': [(test.id(),reason) for test,reason in result.skipped]}
            report_path.write_text(json.dumps(report,indent=2) + '\n',encoding='utf-8')
            print(json.dumps({'tests_run': result.testsRun, 'failures':len(result.failures),
                'errors':len(result.errors), 'skipped':len(result.skipped), 'report':str(report_path)}))
        raise SystemExit(not result.wasSuccessful())
