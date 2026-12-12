"""R7-02: synthetic endpoint regressions on a fresh, verified local cluster."""
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def run(config):
    port = int(config['port'])
    url = f'postgresql://postgres@127.0.0.1:{port}/postgres'
    os.environ.update({
        'DJANGO_SETTINGS_MODULE': 'config.settings', 'DJANGO_USE_SQLITE': 'false',
        'DB_POOL': 'false', 'DATABASE_URL': url, 'DATABASEURL': url, 'Database_url': url,
        'ENROLMENT_DATABASE_URL': url, 'NEW_ENDPOINT_URL': '',
        'ASSISTANT_CONVERSATIONS_DATABASE_URL': '', 'TICKETING_DATABASE_URL': '',
        'AUDIT_DATABASE_URL': '', 'AUDIT_CLONE_DATABASE_URL': '', 'LASR-ADUTIOD-CLNE': '',
        'KBC_ATTENDANCE_DATABASE_URL': '', 'KBCDATABASE': '',
        'RUN_APP_ON_TEST_BRANCH': 'false', 'USE_SECURITY_TEST_BRANCH': 'false',
        'CACHE_URL': '', 'REDIS_URL': '', 'CURRICULUM_WARM': '0', 'NEON_BRANCH_ID': '',
        'LEARNER_RESPONSE_CACHE_SECONDS': '0', 'API_REQUIRE_AUTH': '1',
        'LEARNER_API_REQUIRE_AUTH': '1',
    })
    import django
    django.setup()
    from django.conf import settings
    from django.db import connections
    if set(settings.DATABASES) != {'default', 'enrolment'}:
        raise AssertionError('Unexpected database aliases')
    for alias, db in settings.DATABASES.items():
        assert db['ENGINE'].endswith('postgresql')
        assert db['HOST'] == '127.0.0.1' and int(db['PORT']) == port
        assert db['NAME'] == db['USER'] == 'postgres'
        db['TIME_ZONE'] = None
        connections[alias].timezone_name = '+00:00'
    try:
        for alias in connections:
            with connections[alias].cursor() as cursor:
                cursor.execute("SELECT host(inet_server_addr()),inet_server_port(),"
                               "current_setting('neon.branch_id',true)")
                host, actual_port, branch = cursor.fetchone()
                assert host == '127.0.0.1' and actual_port == port and not branch
        settings.R702_ISOLATED_POSTGRES_PORT = port
        # The direct psycopg reader receives only the verified local endpoint.
        os.environ['KBC_ATTENDANCE_DATABASE_URL'] = url
        print('Verified isolated local PostgreSQL; no migrations or external database access.', flush=True)
        labels = sys.argv[1:] or [
            'learner_api.test_required_attendance_postgres',
            'learner_api.test_kbc_progress_dependency_no_db',
        ]
        suite = unittest.defaultTestLoader.loadTestsFromNames(labels)
        with patch('requests.sessions.Session.request',
                   side_effect=AssertionError('External HTTP is forbidden')):
            return unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful()
    finally:
        connections.close_all()


if __name__ == '__main__':
    from scripts import test_source_activity_ksbs_postgres as isolated
    isolated.run = run
    raise SystemExit(isolated.main())
