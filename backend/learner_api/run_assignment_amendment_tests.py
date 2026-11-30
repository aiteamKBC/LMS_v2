"""Isolated unit runner: in-memory SQLite only, mocked SQL and no live services."""
import sys
import unittest
from pathlib import Path

runner_dir = Path(__file__).resolve().parent
sys.path = [str(runner_dir.parent), *[entry for entry in sys.path if Path(entry).resolve() != runner_dir]]

from django.conf import settings

if settings.configured:
    raise RuntimeError('Run this isolated runner in a fresh Python process.')
settings.configure(
    SECRET_KEY='assignment-amendment-tests-only', DEFAULT_CHARSET='utf-8', USE_TZ=True,
    TIME_ZONE='Europe/London', INSTALLED_APPS=['login'],
    DATABASES={alias: {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}
               for alias in ('default', 'enrolment')},
    CACHES={'default': {'BACKEND': 'django.core.cache.backends.dummy.DummyCache'}},
)
import django
django.setup()

if any(config['ENGINE'] != 'django.db.backends.sqlite3' or config['NAME'] != ':memory:'
       for config in settings.DATABASES.values()):
    raise RuntimeError('Tests require isolated in-memory databases.')

suite = unittest.defaultTestLoader.loadTestsFromNames([
    'learner_api.tests_assignment_amendments', 'learner_api.tests_evidence_retention',
])
result = unittest.TextTestRunner(verbosity=2).run(suite)
sys.exit(not result.wasSuccessful())
