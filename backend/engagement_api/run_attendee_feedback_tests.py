"""Run attendee feedback integration tests in memory, with all network denied.

From repository root: backend/.venv/Scripts/python.exe -m engagement_api.run_attendee_feedback_tests
(set the working directory to backend).
Additional unittest module names may be supplied; the attendee suite always runs.
"""
import os
import socket
import sys
import unittest
from unittest.mock import patch


def main(extra_modules=()):
    os.environ.update(DJANGO_SETTINGS_MODULE='config.settings_coaching_recordings_test', CURRICULUM_WARM='0')
    sys.argv = ['manage.py', 'test']
    connect = socket.socket.connect
    def local_only(sock, address):
        # Windows asyncio uses a loopback socket pair during Django startup.
        if isinstance(address, tuple) and address[0] in ('127.0.0.1', '::1'):
            return connect(sock, address)
        raise AssertionError('External network forbidden')
    with patch.object(socket.socket, 'connect', local_only), \
         patch.object(socket.socket, 'connect_ex', side_effect=AssertionError('External network forbidden')):
        from django.conf import settings
        assert all(value['ENGINE'] == 'django.db.backends.sqlite3' for value in settings.DATABASES.values())
        settings.DATABASES = {key: {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'} for key in settings.DATABASES}
        settings.DATABASE_ROUTERS = []
        settings.DEBUG = True
        import django
        django.setup()
        from django.apps import apps
        from django.db import connections
        from login.models import LoginAccount
        from learner_api.models import Employer, EnrolmentUser, LearnerProfile, PlacementProgramme, PlacementCohort, PlacementGroup
        assert all(conn.vendor == 'sqlite' and conn.settings_dict['NAME'] == ':memory:' for conn in connections.all())
        models = list(apps.get_app_config('engagement_api').get_models()) + [LoginAccount, PlacementProgramme, PlacementCohort, PlacementGroup, EnrolmentUser, LearnerProfile, Employer]
        # No production DDL or migrations are invoked. Use actual model fields,
        # with private table names and no references to unprovisioned app tables.
        for model in models:
            model._meta.db_table = f'attendee_test_{model._meta.model_name}'
            for field in model._meta.local_fields:
                if field.is_relation:
                    field.db_constraint = False
        with connections['default'].schema_editor() as editor:
            for model in models:
                editor.create_model(model)
        # SQLite uses the documented legacy coach projection. These fixture-only
        # columns are absent from the canonical model's query-only aliases.
        with connections['default'].cursor() as cursor:
            table = connections['default'].ops.quote_name(LearnerProfile._meta.db_table)
            cursor.execute(f'ALTER TABLE {table} ADD COLUMN coach_name text')
            cursor.execute(f'ALTER TABLE {table} ADD COLUMN coach_email text')
        suite = unittest.defaultTestLoader.loadTestsFromNames([
            'engagement_api.test_attendee_feedback', *extra_modules,
        ])
        return 0 if unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful() else 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
