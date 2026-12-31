"""Synthetic unit runner: no deployment settings, .env, databases or network.

Run from repository root: python backend/scripts/test_studio_port_no_db.py
"""
import importlib
from pathlib import Path
import socket
import threading
import sys
import unittest
from unittest.mock import patch

_socketpair_state = threading.local()
_connect, _socketpair = socket.socket.connect, socket.socketpair

def isolated_connect(sock, address):
    # Windows asyncio implements its private wake-up pipe using socketpair's
    # loopback pair. Permit only that exact call stack, never application I/O.
    if getattr(_socketpair_state, 'active', False) and address[0] in ('127.0.0.1', '::1'):
        return _connect(sock, address)
    raise AssertionError('Network forbidden in Studio AI tests')

def local_socketpair(*args, **kwargs):
    _socketpair_state.active = True
    try:
        return _socketpair(*args, **kwargs)
    finally:
        _socketpair_state.active = False

def main():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from django.apps import AppConfig
    from django.conf import settings
    from django.db.backends.base.base import BaseDatabaseWrapper

    apps = ['quiz_api', 'coach_api', 'learner_api', 'audit_api', 'manual_audit_api',
        'curriculum_api', 'engagement_api', 'enrolment_api', 'progress_reviews_api',
        'knowledge_base', 'chat', 'mobile_comms', 'integrations',
        'read_models', 'mcp_api', 'login', 'qms_api', 'studio_knowledge_index']
    settings.configure(SECRET_KEY='synthetic-studio-ai-only', USE_TZ=True,
        DEFAULT_AUTO_FIELD='django.db.models.BigAutoField',
        INSTALLED_APPS=['django.contrib.admin.apps.SimpleAdminConfig', 'django.contrib.auth', 'django.contrib.contenttypes', 'django.contrib.sessions'] +
            [AppConfig(name, importlib.import_module(name)) for name in apps],
        DATABASES={alias: {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'} for alias in ('default', 'enrolment')},
        CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}},
        MEDIA_ROOT=str(Path(__file__).parent / 'unused-studio-ai-media'),
        ROOT_URLCONF='learner_api.studio_ai.test_urls', ALLOWED_HOSTS=['testserver'],
        MIDDLEWARE=['django.middleware.csrf.CsrfViewMiddleware'])

    with patch.object(socket.socket, 'connect', isolated_connect), \
         patch.object(socket, 'socketpair', local_socketpair), \
         patch.object(BaseDatabaseWrapper, 'ensure_connection', side_effect=AssertionError('Database forbidden in Studio AI tests')):
        import django
        django.setup()
        names = sys.argv[1:] or ['learner_api.test_studio_port_no_db']
        suite = unittest.defaultTestLoader.loadTestsFromNames(names)
        result = unittest.TextTestRunner(stream=sys.stdout, verbosity=2).run(suite)
        raise SystemExit(not result.wasSuccessful())


def load_tests(loader, tests, pattern):
    from scripts.studio_test_discovery import standalone_suite
    return standalone_suite(__file__)


if __name__ == '__main__':
    main()
