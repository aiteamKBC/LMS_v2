"""Recovery guards and native hours tests with Postgres/network access denied."""
import importlib
from pathlib import Path
import socket
import sqlite3
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'backend'))
import psycopg
from django.db.backends.base.base import BaseDatabaseWrapper

original_sqlite = sqlite3.connect


def memory_only(database, *args, **kwargs):
    if database != ':memory:':
        raise AssertionError('Only in-memory SQLite permitted')
    return original_sqlite(database, *args, **kwargs)


def main():
    with patch.object(BaseDatabaseWrapper, 'ensure_connection', side_effect=AssertionError('External database forbidden')), \
         patch.object(psycopg, 'connect', side_effect=AssertionError('Postgres forbidden')), \
         patch.object(socket.socket, 'connect', side_effect=AssertionError('Network forbidden')), \
         patch.object(sqlite3, 'connect', side_effect=memory_only):
        from django.conf import settings
        from django.apps import AppConfig
        names = ['quiz_api', 'coach_api', 'learner_api', 'audit_api', 'manual_audit_api',
                 'curriculum_api', 'engagement_api', 'enrolment_api', 'progress_reviews_api',
                 'knowledge_base', 'mobile_comms', 'integrations', 'read_models', 'mcp_api', 'login', 'qms_api']
        # Base AppConfig objects deliberately omit project startup hooks.
        apps = ['django.contrib.auth', 'django.contrib.contenttypes', 'django.contrib.sessions'] + [
            AppConfig(n, importlib.import_module(n)) for n in names if (ROOT / 'backend' / n).is_dir()]
        settings.configure(INSTALLED_APPS=apps,
            DATABASES={n: {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}
                       for n in ('default', 'enrolment', 'audit', 'curriculum', 'read_models')},
            SECRET_KEY='isolated-reconciliation-test', USE_TZ=True, TIME_ZONE='Europe/London',
            DEFAULT_AUTO_FIELD='django.db.models.BigAutoField',
            CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}},
            AUTH_USER_MODEL='auth.User', REST_FRAMEWORK={}, ROOT_URLCONF='unused')
        import django
        django.setup()
        suite = unittest.defaultTestLoader.loadTestsFromNames([
            'test_final_reconciliation_guard', 'learner_api.test_extra_activity_progress_no_db',
            'learner_api.tests_canonical_hours'])
        result = unittest.TextTestRunner(verbosity=1).run(suite)
        return 0 if result.wasSuccessful() else 1


if __name__ == '__main__':
    raise SystemExit(main())
