"""Isolated SQLite in-memory notice tests. No real database, email or network."""
import os
import socket
import sys
import unittest
from unittest.mock import patch


def main():
    os.environ['DJANGO_SETTINGS_MODULE'] = 'config.settings_sqlite_test'
    os.environ['LEARNER_API_REQUIRE_AUTH'] = '1'
    sys.argv = [sys.argv[0], 'test']
    from django.conf import settings
    settings.DATABASES = {key: {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}
                          for key in ('default', 'enrolment', 'audit')}
    settings.CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
    original_connect = socket.socket.connect
    def local_only(sock, address):
        if isinstance(address, tuple) and address[0] in ('127.0.0.1', '::1'):
            return original_connect(sock, address)
        raise AssertionError('External network forbidden')
    with patch.object(socket.socket, 'connect', local_only), \
            patch('psycopg.connect', side_effect=AssertionError('PostgreSQL forbidden')), \
            patch('login.email_azure.send_mail', side_effect=AssertionError('Live email forbidden')):
        import django
        django.setup()
        suite = unittest.defaultTestLoader.loadTestsFromNames(['coach_api.tests_unmatched_attendance'])
        return not unittest.TextTestRunner(verbosity=1).run(suite).wasSuccessful()


if __name__ == '__main__':
    sys.exit(main())
