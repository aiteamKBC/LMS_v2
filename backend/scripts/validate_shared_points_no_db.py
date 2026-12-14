"""Run shared Points regressions with Django DB/network denied; SQLite fixtures are memory-only."""
import logging.config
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

real_sqlite_connect = sqlite3.connect

def memory_only(database, *args, **kwargs):
    if database != ':memory:':
        raise AssertionError('Only ephemeral in-memory SQLite fixtures permitted')
    return real_sqlite_connect(database, *args, **kwargs)

from django.db.backends.base.base import BaseDatabaseWrapper

with patch.object(BaseDatabaseWrapper, 'ensure_connection', side_effect=AssertionError('Database forbidden')), \
     patch.object(sqlite3, 'connect', side_effect=memory_only), \
     patch.object(logging.config, 'dictConfig'):
    from django.conf import settings
    settings.CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
    from django.apps import AppConfig
    configs = [AppConfig.create(name) for name in settings.INSTALLED_APPS]
    for config in configs:
        config.ready = lambda: None
    settings.INSTALLED_APPS = configs
    import django
    django.setup()
    with patch.object(socket.socket, 'connect', side_effect=AssertionError('Network forbidden')):
        suite = unittest.defaultTestLoader.loadTestsFromNames([
            'curriculum_api.catalogue.tests.test_web_week_points_no_db',
            'curriculum_api.catalogue.tests.test_lifecycle_commands_boundary_no_db',
            'learner_api.test_studio_points_no_db',
            'learner_api.test_studio_week_no_db',
            'learner_api.test_studio_guidance_no_db',
            'learner_api.test_weekly_presentation_no_db',
        ])
        result = unittest.TextTestRunner(verbosity=1).run(suite)
        raise SystemExit(not result.wasSuccessful())
