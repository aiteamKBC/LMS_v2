"""Run presentation tests with ONLY fresh in-memory SQLite and blocked networking.

No deployment settings or .env is imported. No migrations or production data.
"""
import importlib
from pathlib import Path
import socket
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from django.apps import AppConfig
from django.conf import settings

apps = ['quiz_api', 'coach_api', 'learner_api', 'audit_api', 'manual_audit_api',
        'curriculum_api', 'engagement_api', 'enrolment_api', 'progress_reviews_api',
        'knowledge_base', 'chat', 'mobile_comms', 'integrations', 'read_models',
        'mcp_api', 'login', 'qms_api', 'studio_knowledge_index']
settings.configure(SECRET_KEY='synthetic-presentation-tests-only', USE_TZ=True,
    DEFAULT_AUTO_FIELD='django.db.models.BigAutoField',
    INSTALLED_APPS=['django.contrib.auth', 'django.contrib.contenttypes'] +
        [AppConfig(name, importlib.import_module(name)) for name in apps],
    DATABASES={alias: {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'} for alias in ('default', 'enrolment')},
    DATABASE_ROUTERS=['learner_api.routers.EnrolmentRouter'],
    CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}},
    ALLOWED_HOSTS=['testserver'], MIDDLEWARE=['django.middleware.csrf.CsrfViewMiddleware'])

with patch.object(socket.socket, 'connect', side_effect=AssertionError('Network forbidden in presentation tests')):
    import django
    django.setup()
    from django.db import connections
    assert all(c.settings_dict['ENGINE'] == 'django.db.backends.sqlite3' and c.settings_dict['NAME'] == ':memory:' for c in connections.all())
    print('Verified isolated target: SQLite :memory: for every alias; network blocked; no deployment settings.')
    suite = unittest.defaultTestLoader.loadTestsFromNames(sys.argv[1:] or ['learner_api.test_required_presentation'])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    connections.close_all()
    raise SystemExit(not result.wasSuccessful())
