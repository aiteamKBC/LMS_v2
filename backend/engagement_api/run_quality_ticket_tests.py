"""Run isolated Quality ticket tests; all databases are in-memory, network denied.

From backend: python -m engagement_api.run_quality_ticket_tests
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
        if isinstance(address, tuple) and address[0] in ('127.0.0.1', '::1'):
            return connect(sock, address)
        raise AssertionError('External network forbidden')

    with patch.object(socket.socket, 'connect', local_only), patch.object(
            socket.socket, 'connect_ex', side_effect=AssertionError('External network forbidden')):
        from django.conf import settings
        assert all(value['ENGINE'] == 'django.db.backends.sqlite3' for value in settings.DATABASES.values())
        settings.DATABASES = {key: {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'} for key in settings.DATABASES}
        import django
        django.setup()
        from django.db import connections
        assert all(conn.vendor == 'sqlite' and conn.settings_dict['NAME'] == ':memory:' for conn in connections.all())
        from engagement_api.models import FeedbackQualityTicket
        FeedbackQualityTicket._meta.db_table = 'isolated_feedback_quality_tickets'
        FeedbackQualityTicket._meta.get_field('response').db_constraint = False
        with connections['default'].schema_editor() as editor:
            editor.create_model(FeedbackQualityTicket)
        suite = unittest.defaultTestLoader.loadTestsFromNames([
            'engagement_api.test_quality_ticket_management', 'engagement_api.test_quality_ticket_automation',
            'engagement_api.test_quality_ticket_runtime',
        ])
        return 0 if unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful() else 1


if __name__ == '__main__':
    sys.exit(main())
