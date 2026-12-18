"""Run reporting regressions and shared feedback tests in memory, with no remote I/O.

From backend: .venv/Scripts/python.exe -m engagement_api.run_feedback_reporting_tests
"""
import os
import socket
import sys
import unittest
from unittest.mock import patch


def main():
    os.environ.update(DJANGO_SETTINGS_MODULE='config.settings_coaching_recordings_test', CURRICULUM_WARM='0')
    sys.argv = ['manage.py', 'test']
    connect = socket.socket.connect

    def local_only(sock, address):
        # Windows asyncio creates a loopback socket pair at startup.
        if isinstance(address, tuple) and address[0] in ('127.0.0.1', '::1'):
            return connect(sock, address)
        raise AssertionError('External network forbidden')

    with patch.object(socket.socket, 'connect', local_only), patch.object(
            socket.socket, 'connect_ex', side_effect=AssertionError('External network forbidden')):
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
        from learner_api.models import EnrolmentUser
        assert all(conn.vendor == 'sqlite' and conn.settings_dict['NAME'] == ':memory:' for conn in connections.all())
        models = list(apps.get_app_config('engagement_api').get_models()) + [LoginAccount, EnrolmentUser]
        for model in models:
            model._meta.db_table = f'reporting_test_{model._meta.model_name}'
            for field in model._meta.local_fields:
                if field.is_relation:
                    field.db_constraint = False
        with connections['default'].schema_editor() as editor:
            for model in models:
                editor.create_model(model)
        suite = unittest.defaultTestLoader.loadTestsFromNames([
            'engagement_api.test_learner_satisfaction',
            'engagement_api.test_feedback_reporting', 'engagement_api.test_attendee_feedback',
            'engagement_api.test_module_feedback',
            'coach_api.test_quality_overview_paging_no_db',
        ])
        return 0 if unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful() else 1


if __name__ == '__main__':
    sys.exit(main())
