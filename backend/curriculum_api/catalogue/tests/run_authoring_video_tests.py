r"""Isolated media regression runner; never invokes the external schema runner.

From backend: .venv\Scripts\python.exe -m curriculum_api.catalogue.tests.run_authoring_video_tests
Only the three video tables are provisioned in fresh in-memory SQLite databases.
Storage/provider operations are mocked by the suites; external sockets are blocked.
"""
import importlib
import os
import socket
import sys
import unittest
from unittest.mock import patch


def main():
    os.environ['DJANGO_SETTINGS_MODULE'] = 'config.settings_sqlite_test'
    os.environ['CURRICULUM_WARM'] = '0'
    os.environ['BUNNY_STREAM_ENABLED'] = 'false'
    os.environ['BUNNY_RECORDING_DIRECT_ENABLED'] = 'false'
    os.environ['BUNNY_LIVE_RECORDING_ENABLED'] = 'false'
    sys.argv = ['manage.py', 'test']

    from django.conf import settings
    settings.DATABASES = {
        alias: {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}
        for alias in ('default', 'enrolment')
    }
    from django.db import connections
    assert all(db.settings_dict['ENGINE'] == 'django.db.backends.sqlite3'
               and db.settings_dict['NAME'] == ':memory:' for db in connections.all())

    connect = socket.socket.connect

    def isolated_connect(sock, address):
        # Windows asyncio uses a loopback socket pair during framework import.
        if isinstance(address, tuple) and address[0] in ('127.0.0.1', '::1'):
            return connect(sock, address)
        raise AssertionError('External network access is forbidden in media regression tests.')

    with patch.object(socket.socket, 'connect', isolated_connect):
        import django
        django.setup()
        from django.db import connection
        from django.db.migrations.state import ProjectState
        from django.test.utils import setup_test_environment, teardown_test_environment

        state = ProjectState()
        for name in ('0077_curriculum_video_import', '0078_curriculum_video_changes', '0091_curriculum_video_source'):
            migration = importlib.import_module('curriculum_api.migrations.' + name).Migration(name, 'curriculum_api')
            with connection.schema_editor() as editor:
                state = migration.apply(state, editor)

        suite = unittest.TestLoader().loadTestsFromNames([
            'curriculum_api.catalogue.tests.' + name for name in (
                'test_authoring_video_dispatch', 'test_video_imports', 'test_video_uploads',
                'test_video_changes', 'test_video_dedup',
            )
        ])
        setup_test_environment()
        try:
            result = unittest.TextTestRunner(verbosity=2).run(suite)
        finally:
            teardown_test_environment()
            connections.close_all()
    return 0 if result.wasSuccessful() else 1


if __name__ == '__main__':
    raise SystemExit(main())
