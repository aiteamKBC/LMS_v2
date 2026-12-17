"""Run Overall and shared-reader regressions with all DB/network access denied."""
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

from django.db.backends.base.base import BaseDatabaseWrapper

with patch.object(BaseDatabaseWrapper, 'ensure_connection', side_effect=AssertionError('Database forbidden')), \
     patch.object(sqlite3, 'connect', side_effect=AssertionError('SQLite writes/reads forbidden')), \
     patch.object(logging.config, 'dictConfig'):
    from django.conf import settings
    from django.apps import AppConfig
    configs = [AppConfig.create(name) for name in settings.INSTALLED_APPS]
    for config in configs:
        config.ready = lambda: None
    settings.INSTALLED_APPS = configs
    import django
    django.setup()
    with patch.object(socket.socket, 'connect', side_effect=AssertionError('Network forbidden')):
        suite = unittest.defaultTestLoader.loadTestsFromNames([
            'learner_api.test_overall_otjh_no_db',
            'learner_api.test_canonical_learning_no_db',
            'learner_api.test_canonical_metrics_bulk_no_db',
            'learner_api.test_otjh_summary_programme_no_db',
            'learner_api.test_monthly_actual_cache_no_db',
        ])
        result = unittest.TextTestRunner(verbosity=1).run(suite)
        raise SystemExit(not result.wasSuccessful())
