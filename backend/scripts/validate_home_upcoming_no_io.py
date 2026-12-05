"""Run Upcoming assignment regressions without a database or external network.

From the repository root:
    backend/.venv/Scripts/python.exe -B backend/scripts/validate_home_upcoming_no_io.py
Optional arguments select additional unittest modules under the same I/O guard.
"""
import http.client
import os
from pathlib import Path
import socket
import sys
import unittest
import urllib.request
from unittest.mock import patch


modules = sys.argv[1:] or [
    'learner_api.test_home_upcoming_assignments_no_db',
    'learner_api.tests_learning_plan_group_sync',
    'learner_api.test_training_plan_dashboard_perf_no_db',
]
os.environ['DJANGO_SETTINGS_MODULE'] = 'config.settings_sqlite_test'
os.environ['CURRICULUM_WARM'] = '0'
sys.argv = [sys.argv[0], 'test']
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from django.db.backends.base.base import BaseDatabaseWrapper
import requests


with patch.object(BaseDatabaseWrapper, 'ensure_connection', side_effect=AssertionError('Database forbidden')), \
     patch.object(requests.sessions.Session, 'request', side_effect=AssertionError('HTTP forbidden')), \
     patch.object(urllib.request, 'urlopen', side_effect=AssertionError('HTTP forbidden')), \
     patch.object(http.client.HTTPConnection, 'connect', side_effect=AssertionError('HTTP forbidden')):
    import django
    from django.conf import settings

    assert all(config['ENGINE'] == 'django.db.backends.sqlite3' for config in settings.DATABASES.values())
    settings.CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
    django.setup()
    # Windows app loading can use a local socketpair. Database and HTTP access
    # stay blocked during setup; all network connects are blocked for the tests.
    with patch.object(socket.socket, 'connect', side_effect=AssertionError('Network forbidden')), \
         patch.object(socket, 'create_connection', side_effect=AssertionError('Network forbidden')):
        suite = unittest.defaultTestLoader.loadTestsFromNames(modules)
        result = unittest.TextTestRunner(verbosity=1).run(suite)
        raise SystemExit(not result.wasSuccessful())
