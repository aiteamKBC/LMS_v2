"""Test migration and attendee flows on a new disposable local PostgreSQL cluster.

Never reads application database URLs. Uses installed PostgreSQL binaries only.
From backend: .venv/Scripts/python.exe -m engagement_api.run_attendee_feedback_postgres_tests
"""
import argparse
from copy import deepcopy
import importlib
import os
from pathlib import Path
import socket
import subprocess
import sys
import unittest
from unittest.mock import patch
from uuid import uuid4


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pg-bin', type=Path, default=Path('C:/Program Files/PostgreSQL/18/bin'))
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2] / '.local-runtime'
    directory = root / ('attendee-feedback-pg-' + uuid4().hex[:12])
    directory.mkdir(parents=True)
    if directory.resolve().parent != root.resolve():
        raise RuntimeError('Local test cluster must remain within .local-runtime.')
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
    flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
    def command(name, *arguments):
        log_path = root / f'{directory.name}-{name}.log'
        # Windows server processes can inherit pipe handles from pg_ctl. A file
        # avoids keeping communicate() blocked after the server is already ready.
        with log_path.open('w', encoding='utf-8') as output:
            completed = subprocess.run([str(args.pg_bin / name), *map(str, arguments)],
                                       stdout=output, stderr=subprocess.STDOUT, text=True,
                                       creationflags=flags, timeout=60)
        if completed.returncode:
            raise RuntimeError(f'{name} failed: {log_path.read_text(encoding="utf-8", errors="replace")}')
    command('initdb', '-D', directory, '-U', 'attendee_test', '-A', 'trust', '--no-locale', '--encoding=UTF8')
    started = False
    try:
        command('pg_ctl', '-D', directory, '-l', directory / 'server.log', '-o', f'-h 127.0.0.1 -p {port}', '-w', 'start')
        started = True
        import psycopg
        from psycopg import sql
        target = dict(host='127.0.0.1', port=port, user='attendee_test', connect_timeout=5)
        name = 'lms_attendee_' + uuid4().hex
        with psycopg.connect(**target, dbname='postgres', autocommit=True) as admin:
            def verify():
                actual = admin.execute("SELECT host(inet_server_addr()),inet_server_port(),current_setting('data_directory')").fetchone()
                if actual[:2] != ('127.0.0.1', port) or Path(actual[2]).resolve() != directory.resolve():
                    raise RuntimeError('Unexpected local PostgreSQL target; refusing database writes.')
            verify()
            print('Verified newly initialized local PostgreSQL cluster and disposable database; external services denied.')
            admin.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
            try:
                return run(target, name)
            finally:
                from django.db import connections
                connections.close_all()
                verify()
                admin.execute(sql.SQL('DROP DATABASE {}').format(sql.Identifier(name)))
    finally:
        if started:
            command('pg_ctl', '-D', directory, '-m', 'fast', '-w', 'stop')


def run(target, name):
    os.environ.update(DJANGO_SETTINGS_MODULE='config.settings_coaching_recordings_test', CURRICULUM_WARM='0')
    sys.argv = ['manage.py', 'test']
    from django.conf import settings
    assert all(value['ENGINE'] == 'django.db.backends.sqlite3' for value in settings.DATABASES.values())
    config = dict(ENGINE='django.db.backends.postgresql', NAME=name, HOST=target['host'], PORT=target['port'],
                  USER=target['user'], PASSWORD='', CONN_MAX_AGE=0, OPTIONS={'connect_timeout': 5})
    settings.DATABASES = {alias: deepcopy(config) for alias in settings.DATABASES}
    settings.DATABASE_ROUTERS = []
    settings.DEBUG = True
    settings.ATTENDEE_TEST_ISOLATED = True
    connect = socket.socket.connect
    import psycopg
    database_connect = psycopg.Connection.connect
    def isolated_database_only(conninfo='', **kwargs):
        params = psycopg.conninfo.conninfo_to_dict(conninfo, **kwargs)
        if (params.get('host') != target['host'] or int(params.get('port', 0)) != target['port']
                or params.get('dbname') != name or params.get('user') != target['user']):
            raise AssertionError('Unverified database target forbidden')
        return database_connect(conninfo, **kwargs)
    def local_only(sock, address):
        if isinstance(address, tuple) and address[0] in ('127.0.0.1', '::1'):
            return connect(sock, address)
        raise AssertionError('External network forbidden')
    with patch.object(psycopg.Connection, 'connect', side_effect=isolated_database_only), \
         patch.object(socket.socket, 'connect', local_only), \
         patch.object(socket.socket, 'connect_ex', side_effect=AssertionError('External network forbidden')):
        import django
        django.setup()
        from django.apps import apps
        from django.db import connections
        from learner_api.models import Employer, EnrolmentUser, LearnerProfile, PlacementProgramme, PlacementCohort, PlacementGroup, PlacementCoach
        from login.models import LoginAccount
        from .models import Event, FeedbackEventRecipient, FeedbackForm
        conn = connections['default']
        with conn.cursor() as cursor:
            cursor.execute("SELECT current_database(),host(inet_server_addr()),inet_server_port()")
            assert cursor.fetchone() == (name, '127.0.0.1', target['port'])
            cursor.execute("SELECT count(*) FROM information_schema.tables WHERE table_schema NOT IN ('pg_catalog','information_schema')")
            assert cursor.fetchone()[0] == 0
        models = list(apps.get_app_config('engagement_api').get_models()) + [
            LoginAccount, PlacementProgramme, PlacementCohort, PlacementGroup, PlacementCoach,
            EnrolmentUser, LearnerProfile, Employer,
        ]
        schemas = {model._meta.db_table.split('"."')[0].strip('"') for model in models if '"."' in model._meta.db_table}
        with conn.cursor() as cursor:
            for schema in schemas:
                cursor.execute(f'CREATE SCHEMA {conn.ops.quote_name(schema)}')
        for model in models:
            for field in model._meta.local_fields:
                if field.is_relation:
                    field.db_constraint = False
        with conn.schema_editor() as editor:
            for model in models:
                if model._meta.model_name not in {'feedbackattendeeemailsetting', 'feedbackassignmentnotice', 'feedbackqrpublication', 'feedbackqrresponse'}:
                    editor.create_model(model)
        legacy_event = Event.objects.create(title='Preserved event', description='', date='', time='', location='', type='online', organizer='Test')
        legacy_recipient = FeedbackEventRecipient.objects.create(event=legacy_event, attendee_name='Preserved guest', attendee_email='preserved@example.test')
        with conn.cursor() as cursor:
            cursor.execute('''ALTER TABLE "Feedback".feedback_event_recipients DROP COLUMN form_id,
                DROP COLUMN organization, ALTER COLUMN event_id SET NOT NULL;
                ALTER TABLE "Feedback".feedback_forms ADD CONSTRAINT old_form_type_check
                  CHECK (form_type IN ('general','post_lecture','post_event','event_rsvp','post_mcm_review',
                    'post_progress_review','post_progress_review_employer','post_epa_review','mid_module','end_module'));''')
        migration = importlib.import_module('engagement_api.migrations.0017_attendee_feedback')
        for _ in range(2):
            with conn.schema_editor() as editor:
                migration.install(None, editor)
        email_migration = importlib.import_module('engagement_api.migrations.0018_attendee_email_settings')
        for _ in range(2):
            with conn.schema_editor() as editor:
                email_migration.install(None, editor)
        notice_migration = importlib.import_module('engagement_api.migrations.0020_feedback_assignment_notices')
        for _ in range(2):
            with conn.schema_editor() as editor:
                notice_migration.install(None, editor)
        qr_migration = importlib.import_module('engagement_api.migrations.0021_feedback_qr')
        for _ in range(2):
            with conn.schema_editor() as editor:
                qr_migration.install(None, editor)
        with conn.cursor() as cursor:
            cursor.execute((Path(__file__).resolve().parents[1] / 'sql/2026-11-30_online_event_feedback_email_settings.sql').read_text(encoding='utf-8'), params=None)
        legacy_recipient.refresh_from_db()
        assert legacy_recipient.event_id == legacy_event.pk and legacy_recipient.form_id is None
        assert legacy_recipient.attendee_email == 'preserved@example.test' and legacy_recipient.organization == ''
        with conn.cursor() as cursor:
            cursor.execute("SELECT column_name,is_nullable FROM information_schema.columns WHERE table_schema='Feedback' AND table_name='feedback_event_recipients' AND column_name IN ('event_id','form_id','organization') ORDER BY column_name")
            assert cursor.fetchall() == [('event_id', 'YES'), ('form_id', 'YES'), ('organization', 'NO')]
        print('PASS: migration applied twice; previous event recipient preserved; new columns verified.')
        suite = unittest.defaultTestLoader.loadTestsFromNames([
            'engagement_api.test_attendee_feedback', 'engagement_api.test_assignment_notices', 'engagement_api.test_qr_feedback',
            'engagement_api.test_employer_review_emails',
        ])
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event as ThreadEvent
        from django.db import IntegrityError, transaction
        from . import attendee_feedback

        class PostgreSQLAttendeeTests(unittest.TestCase):
            def setUp(self):
                self.form = FeedbackForm.objects.create(title='Concurrent synthetic form', form_type='attendee_feedback',
                                                       status='published', created_by='Test')

            def test_roster_source_and_case_insensitive_uniqueness_constraints(self):
                FeedbackEventRecipient.objects.create(form=self.form, attendee_name='Guest', attendee_email='unique@example.test')
                with self.assertRaises(IntegrityError), transaction.atomic():
                    FeedbackEventRecipient.objects.create(form=self.form, attendee_name='Duplicate', attendee_email='UNIQUE@example.test')
                with self.assertRaises(IntegrityError), transaction.atomic():
                    FeedbackEventRecipient.objects.create(attendee_name='No source', attendee_email='nosource@example.test')
                with self.assertRaises(IntegrityError), transaction.atomic():
                    FeedbackEventRecipient.objects.create(form=self.form, event_id=1, attendee_name='Two sources', attendee_email='both@example.test')

            def test_concurrent_distribution_sends_one_invitation(self):
                FeedbackEventRecipient.objects.create(form=self.form, attendee_name='Guest', attendee_email='concurrent@example.test')
                sending, release, second_lock = ThreadEvent(), ThreadEvent(), ThreadEvent()
                def send(**kwargs):
                    sending.set()
                    if not release.wait(10):
                        raise AssertionError('Test synchronization timed out')
                    return True, 'ok'
                def task(second=False):
                    connection = connections['default']
                    def wrapper(execute, sql, params, many, context):
                        if second and 'FOR UPDATE' in sql:
                            second_lock.set()
                        return execute(sql, params, many, context)
                    try:
                        with connection.execute_wrapper(wrapper):
                            return attendee_feedback.send_pending(self.form.pk)
                    finally:
                        connection.close()
                with patch.object(attendee_feedback.email_azure, 'send_mail', side_effect=send) as mail:
                    with ThreadPoolExecutor(max_workers=2) as executor:
                        first = executor.submit(task)
                        try:
                            self.assertTrue(sending.wait(5))
                            second = executor.submit(task, True)
                            self.assertTrue(second_lock.wait(5))
                        finally:
                            release.set()
                        self.assertEqual(first.result(timeout=10)['sent'] + second.result(timeout=10)['sent'], 1)
                    self.assertEqual(mail.call_count, 1)
        suite.addTests(unittest.defaultTestLoader.loadTestsFromTestCase(PostgreSQLAttendeeTests))
        suite.addTests(unittest.defaultTestLoader.loadTestsFromName('engagement_api.test_lecture_attribution'))
        suite.addTests(unittest.defaultTestLoader.loadTestsFromName('engagement_api.test_lecture_mail'))
        suite.addTests(unittest.defaultTestLoader.loadTestsFromName('engagement_api.test_lecture_events'))
        suite.addTests(unittest.defaultTestLoader.loadTestsFromName('engagement_api.test_learner_review_mail'))
        return 0 if unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful() else 1


if __name__ == '__main__':
    sys.exit(main())
