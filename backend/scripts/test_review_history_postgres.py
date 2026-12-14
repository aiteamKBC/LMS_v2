"""Run T1 review-history regressions in a fresh local PostgreSQL cluster.

Uses the existing disposable-cluster provisioner, never migrations or an
application database. Set POSTGRES_BIN to installed initdb/pg_ctl binaries.
"""
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def run(config):
    port = int(config['port'])
    local_url = f'postgresql://postgres@127.0.0.1:{port}/postgres'
    os.environ.update({
        'DJANGO_SETTINGS_MODULE': 'config.settings',
        'DJANGO_USE_SQLITE': 'false', 'DB_POOL': 'false',
        'DATABASE_URL': local_url, 'DATABASEURL': local_url,
        'Database_url': local_url, 'ENROLMENT_DATABASE_URL': local_url,
        'NEW_ENDPOINT_URL': '', 'ASSISTANT_CONVERSATIONS_DATABASE_URL': '',
        'TICKETING_DATABASE_URL': '', 'AUDIT_DATABASE_URL': '',
        'AUDIT_CLONE_DATABASE_URL': '', 'LASR-ADUTIOD-CLNE': '',
        'KBC_ATTENDANCE_DATABASE_URL': '', 'RUN_APP_ON_TEST_BRANCH': 'false',
        'USE_SECURITY_TEST_BRANCH': 'false', 'NEON_BRANCH_ID': '',
        'CACHE_URL': '', 'REDIS_URL': '', 'CURRICULUM_WARM': '0',
    })
    import django
    django.setup()
    from django.conf import settings
    from django.db import connections

    if set(settings.DATABASES) != {'default', 'enrolment'}:
        raise AssertionError('Unexpected database aliases')
    for alias, database in settings.DATABASES.items():
        assert database['ENGINE'].endswith('postgresql'), alias
        assert database['HOST'] == '127.0.0.1', alias
        assert int(database['PORT']) == port, alias
        assert database['NAME'] == database['USER'] == 'postgres', alias
        # The portable PostgreSQL bundle has no named timezone data. Keep
        # application Europe/London date semantics, setting only DB sessions.
        database['TIME_ZONE'] = None
        connections[alias].timezone_name = '+00:00'

    try:
        for alias in connections:
            with connections[alias].cursor() as cursor:
                cursor.execute("SELECT host(inet_server_addr()), inet_server_port(), "
                               "current_setting('neon.branch_id', true)")
                host, actual_port, branch = cursor.fetchone()
                assert host == '127.0.0.1' and actual_port == port and not branch
        print('Verified fresh local PostgreSQL; both aliases isolated; no migrations.', flush=True)
        settings.T1_ISOLATED_POSTGRES_PORT = port
        labels = [
            'learner_api.tests_review_history',
            'learner_api.test_review_history_no_db',
            'learner_api.test_historical_review_presentation.HistoricalEnrichmentTests',
            'learner_api.test_review_history_postgres',
        ]
        suite = unittest.defaultTestLoader.loadTestsFromNames(labels)
        # No review-history read should call any live HTTP integration.
        with patch('requests.sessions.Session.request',
                   side_effect=AssertionError('Live HTTP is forbidden in T1 tests')):
            return unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful()
    finally:
        connections.close_all()


def main():
    from scripts import test_source_activity_ksbs_postgres as isolated
    isolated.run = run
    return isolated.main()


if __name__ == '__main__':
    raise SystemExit(main())
