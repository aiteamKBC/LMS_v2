"""Offline Overview regression suites; optional guarded SELECT-only Dev check."""
import argparse
import json
import logging.config
import os
from pathlib import Path
import socket
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--read-only', action='store_true')
args = parser.parse_args()
os.environ['DJANGO_SETTINGS_MODULE'] = 'config.settings_sqlite_test'
os.environ['CURRICULUM_WARM'] = '0'
# Test cache operations must never reach the application's Redis instance.
os.environ['CACHE_URL'] = ''
os.environ['REDIS_URL'] = ''
from django.db.backends.base.base import BaseDatabaseWrapper

with patch.object(BaseDatabaseWrapper, 'ensure_connection', side_effect=AssertionError('Django database forbidden')), \
     patch.object(logging.config, 'dictConfig'):
    import django
    django.setup()
    if not args.read_only:
        with patch.object(socket.socket, 'connect', side_effect=AssertionError('Network forbidden')):
            suite = unittest.defaultTestLoader.loadTestsFromNames([
                'learner_api.test_dashboard_course_visibility_no_db',
                'learner_api.test_dashboard_tabs_no_db',
                'learner_api.test_dashboard_overview_no_db',
                'learner_api.test_my_learning_subject_ref_no_db',
            ])
            result = unittest.TextTestRunner(verbosity=1).run(suite)
            raise SystemExit(not result.wasSuccessful())

    from scripts.verify_inclusion_canonical_targets import connect_development
    from learner_api import dashboard_course_visibility as visibility, my_learning
    with connect_development() as connection:
        owner = connection.execute('SELECT id FROM "Learner".learners WHERE enrolment_id=%s', [237]).fetchone()[0]
        rows = connection.execute('''
            SELECT 'legacy:'||s.source_course_ref,s.curriculum_module_ref,s.source_course_title
            FROM curriculum.source_courses s
            JOIN "Learner".learner_source_course_memberships m ON m.source_course_id=s.id
            WHERE m.learner_id=%s AND m.deleted_at IS NULL AND s.deleted_at IS NULL
            UNION ALL
            SELECT 'current:'||m.module_catalogue_id,m.module_catalogue_id,m.title
            FROM curriculum.modules m
            JOIN "Learner".learner_training_plan_modules p ON p.curriculum_module_id=m.module_catalogue_id
            WHERE p.learner_id=%s AND p.retired_at IS NULL
        ''', [owner, owner]).fetchall()
        payload = {
            'modules': [{'id': identity, 'moduleId': module, 'title': title} for identity, module, title in rows],
            'programme': [{'id': identity, 'title': title, 'percent': None} for identity, _, title in rows],
            'metrics': {'preservation_check': True}, 'hours': {'preservation_check': True},
        }

        def query(sql, params):
            cursor = connection.execute(sql, params)
            names = [column.name for column in cursor.description]
            return [dict(zip(names, row)) for row in cursor.fetchall()]

        with patch.object(visibility, 'connections', {'enrolment': connection}), \
             patch.object(my_learning.canonical, 'query', side_effect=query):
            result = visibility.without_free_course_charts(payload, SimpleNamespace(_canonical_profile={'id': owner}))
        for section in ('modules', 'programme'):
            assert any(row['id'] == 'legacy:101477' for row in payload[section]), 'Screenshot fixture changed'
            assert all(row['id'] != 'legacy:101477' for row in result[section]), 'Historical Free Course remained visible'
            assert {r['id'] for r in result[section]} == {r['id'] for r in payload[section]} - {'legacy:101477'}, 'Unrelated module hidden'
        assert result['metrics'] is payload['metrics'] and result['hours'] is payload['hours']
        print(json.dumps({'read_only': True, 'modules_before': len(payload['modules']),
                          'modules_after': len(result['modules']),
                          'programme_before': len(payload['programme']),
                          'programme_after': len(result['programme']),
                          'totals_unchanged': True}))
