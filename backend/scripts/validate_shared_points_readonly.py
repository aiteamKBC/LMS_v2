"""Explicit read-only Dev compatibility runner. Never creates a test database."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from django.db.backends.base.base import BaseDatabaseWrapper

original = BaseDatabaseWrapper.ensure_connection


def denied(self):
    raise RuntimeError('Database access forbidden during bootstrap')


BaseDatabaseWrapper.ensure_connection = denied
from config import settings as actual
from django.conf import settings
from django.apps import AppConfig

HOST = 'ep-odd-grass-ab4t9q2o.eu-west-2.aws.neon.tech'
allowed = (HOST, HOST.replace('.eu-', '-pooler.eu-'))
for alias in ('default', 'enrolment'):
    db = actual.DATABASES[alias]
    if db['ENGINE'] != 'django.db.backends.postgresql' or db['HOST'] not in allowed or db['NAME'] != 'neondb':
        raise RuntimeError('Unexpected database target')
config = {key: getattr(actual, key) for key in dir(actual) if key.isupper()}
db = dict(actual.DATABASES['enrolment'])
db.update(HOST=HOST, CONN_MAX_AGE=0)
db['OPTIONS'] = {'sslmode': 'require', 'connect_timeout': 15, 'application_name': 'shared_points_readonly_validation',
                 'options': '-c default_transaction_read_only=on -c statement_timeout=30000 -c row_security=off'}
config['DATABASES'] = {'default': dict(db), 'enrolment': dict(db)}
settings.configure(**config)
apps = [AppConfig.create(name) for name in settings.INSTALLED_APPS]
for app in apps:
    app.ready = lambda: None
settings.INSTALLED_APPS = apps
import django
django.setup()


def only_readonly_dev(self):
    d = self.settings_dict
    if (self.alias not in ('default', 'enrolment') or d['HOST'] != HOST or d['NAME'] != 'neondb'
            or 'default_transaction_read_only=on' not in d['OPTIONS'].get('options', '')):
        raise RuntimeError('Only pinned read-only Dev connections permitted')
    return original(self)


BaseDatabaseWrapper.ensure_connection = only_readonly_dev
suite = unittest.defaultTestLoader.loadTestsFromName('learner_api.test_shared_points_readonly')
result = unittest.TextTestRunner(verbosity=1).run(suite)
raise SystemExit(not result.wasSuccessful())
