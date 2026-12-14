"""Run video regression tests against a fresh in-memory SQLite database.

Usage (from backend): python -m curriculum_api.meetings.tests.run_video_import_tests
The production migration is applied to the empty database before testing. No
application database, fixture reset, external HTTP call or deployment is used.
"""
import importlib
import os
import sys
import unittest
from unittest.mock import patch


def main():
    os.environ['DJANGO_SETTINGS_MODULE'] = 'config.settings_sqlite_test'
    os.environ['CURRICULUM_WARM'] = '0'
    os.environ['BUNNY_STREAM_ENABLED'] = 'false'
    # Developer .env files may enable real transfer backends. Each test that
    # exercises a cutover opts in explicitly; the regression baseline is local.
    os.environ['BUNNY_RECORDING_DIRECT_FETCH_ENABLED'] = 'false'
    os.environ['BUNNY_LIVE_RECORDING_UPLOADS_ENABLED'] = 'false'
    # The existing app startup hooks recognise test mode and do not start warmers.
    sys.argv = ['manage.py', 'test']
    from django.conf import settings
    settings.DATABASES = {name: {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}
                          for name in ('default', 'enrolment')}
    import django
    django.setup()
    from django.db import connection, connections
    from django.db.migrations.state import ProjectState
    assert all(c.settings_dict['ENGINE'] == 'django.db.backends.sqlite3'
               and c.settings_dict['NAME'] == ':memory:' for c in connections.all())
    with patch('socket.socket.connect', side_effect=AssertionError('External network disabled in regression tests')):
        state = ProjectState()
        with connection.schema_editor() as editor:
            for name in ('0077_curriculum_video_import', '0078_curriculum_video_changes', '0091_curriculum_video_source'):
                migration = importlib.import_module('curriculum_api.migrations.' + name).Migration(name, 'curriculum_api')
                state = migration.apply(state, editor)
        suite = unittest.defaultTestLoader.loadTestsFromNames([
            'curriculum_api.catalogue.tests.test_bunny_stream', 'curriculum_api.catalogue.tests.test_video_imports',
            'curriculum_api.catalogue.tests.test_video_uploads',
            'curriculum_api.catalogue.tests.test_bunny_programme_collections',
            'curriculum_api.meetings.tests.test_bunny_module_collections',
            'curriculum_api.meetings.tests.test_bunny_live_recording_collections',
            'curriculum_api.meetings.tests.test_live_recording_routing',
            'curriculum_api.test_recording_direct_fetch',
            'curriculum_api.test_recording_channel_source',
            'curriculum_api.meetings.tests.test_tutor_video_policy_no_db',
            'curriculum_api.meetings.tests.test_tutor_video_jobs',
            'curriculum_api.meetings.tests.test_tutor_video_evidence',
            'curriculum_api.meetings.tests.test_tutor_video_approval',
            'curriculum_api.meetings.tests.test_tutor_video_staff',
            'curriculum_api.meetings.tests.test_recording_identities',
            'curriculum_api.test_recording_backoff',
            'curriculum_api.meetings.tests.test_recording_retry_backoff',
            'curriculum_api.meetings.tests.test_recording_health',
            'curriculum_api.meetings.tests.test_recording_identity_command',
            'curriculum_api.meetings.tests.test_tutor_video_recovery',
            'curriculum_api.meetings.tests.test_tutor_video_encoding',
            'curriculum_api.meetings.tests.test_tutor_video_vision',
            'curriculum_api.test_tutor_video_layouts',
            'curriculum_api.meetings.tests.test_tutor_video_speaker',
            'curriculum_api.meetings.tests.test_tutor_video_names',
            'curriculum_api.meetings.tests.test_tutor_video_gallery',
            'curriculum_api.meetings.tests.test_tutor_video_rebuild',
            'curriculum_api.meetings.tests.test_tutor_video_parts',
            'curriculum_api.meetings.tests.test_session_worker_preflight',
            'curriculum_api.meetings.tests.test_session_bunny',
            'curriculum_api.meetings.tests.test_session_captions',
            'curriculum_api.catalogue.tests.test_youtube_download',
            'curriculum_api.catalogue.tests.test_video_changes',
            'curriculum_api.catalogue.tests.test_video_dedup',
            'curriculum_api.catalogue.tests.test_free_course_video_worker',
            'curriculum_api.catalogue.tests.tests_upload_storage.LocalBackendTests',
            'curriculum_api.catalogue.tests.tests_upload_storage.AzureBackendTests',
            'curriculum_api.catalogue.tests.tests_upload_storage.RangeServingTests',
        ])
        from django.test.utils import setup_test_environment, teardown_test_environment
        setup_test_environment()
        try:
            result = unittest.TextTestRunner(verbosity=1).run(suite)
        finally:
            teardown_test_environment()
    return 0 if result.wasSuccessful() else 1


if __name__ == '__main__':
    sys.exit(main())
