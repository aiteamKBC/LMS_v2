"""Run real booking persistence against an explicitly disposable Docker fixture.

Prerequisite (no app servers, migrations or shared database access):
  docker run -d --rm --name lms-mcm-fk-synthetic --label lms.task=mcm-fk-synthetic \
    -p 127.0.0.1::5432 --tmpfs /var/lib/postgresql/data \
    -e POSTGRES_HOST_AUTH_METHOD=trust -e POSTGRES_DB=lms_mcm_fk_test postgres:17-alpine
Then run this script with the backend virtualenv. Stop that container afterwards.
The fixture represents existing application tables; it changes no shared schema.
"""
import json
import logging
import os
from pathlib import Path
import socket
import subprocess
import sys
import unittest
from contextlib import ExitStack
from unittest.mock import patch


def main():
    container = json.loads(subprocess.check_output(
        ['docker', 'inspect', 'lms-mcm-fk-synthetic'], text=True))[0]
    assert container['Config']['Labels'].get('lms.task') == 'mcm-fk-synthetic'
    assert container['Config']['Image'] == 'postgres:17-alpine'
    assert container['State']['Running'] and container['HostConfig']['AutoRemove']
    assert '/var/lib/postgresql/data' in container['HostConfig']['Tmpfs']
    assert not container['HostConfig'].get('Binds')
    binding, = container['NetworkSettings']['Ports']['5432/tcp']
    assert binding['HostIp'] == '127.0.0.1'
    port = int(binding['HostPort'])
    os.environ['DJANGO_SETTINGS_MODULE'] = 'config.settings_sqlite_test'
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from django.conf import settings
    settings.DATABASES = {alias: dict(ENGINE='django.db.backends.postgresql', NAME='lms_mcm_fk_test',
        USER='postgres', PASSWORD='', HOST='127.0.0.1', PORT=str(port)) for alias in ('default', 'enrolment')}
    settings.CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
    settings.EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'
    settings.CURRICULUM_ALLOW_RUNTIME_SCHEMA_BOOTSTRAP = False
    settings.MCM_LINKAGE_TEST = True
    settings.MCM_LINKAGE_PROFILE = '--profile' in sys.argv
    settings.PERFORMANCE_DIAGNOSTICS = settings.MCM_LINKAGE_PROFILE
    settings.DEBUG = True
    settings.COACH_TEST_MODE = False
    logging.disable(logging.CRITICAL)
    import requests
    import urllib.request
    import http.client
    from django.db.backends.base.base import BaseDatabaseWrapper
    original_connect = BaseDatabaseWrapper.ensure_connection
    original_socket_connect = socket.socket.connect

    def guarded_connect(db):
        config = db.settings_dict
        assert (config['ENGINE'], config['HOST'], config['NAME'], int(config['PORT'])) == (
            'django.db.backends.postgresql', '127.0.0.1', 'lms_mcm_fk_test', port)
        return original_connect(db)

    def guarded_socket(sock, address):
        # Windows asyncio also uses a local TCP socket pair for its self-pipe.
        assert address[0] in ('127.0.0.1', '::1'), 'External network forbidden'
        return original_socket_connect(sock, address)

    with ExitStack() as stack:
        stack.enter_context(patch.object(BaseDatabaseWrapper, 'ensure_connection', guarded_connect))
        stack.enter_context(patch.object(socket.socket, 'connect', guarded_socket))
        for target in ((requests.sessions.Session, 'request'), (urllib.request, 'urlopen'),
                       (http.client.HTTPConnection, 'connect')):
            stack.enter_context(patch.object(*target, side_effect=AssertionError('HTTP forbidden')))
        import django
        django.setup()
        # Audit-history persistence is outside this isolated booking fixture.
        stack.enter_context(patch('curriculum_api.versioning.record_rows'))
        from django.db import connection, connections
        with connection.cursor() as cursor:
            cursor.execute('SELECT current_database(), inet_server_port(), current_setting(\'data_directory\')')
            database, server_port, directory = cursor.fetchone()
            assert database == 'lms_mcm_fk_test' and server_port == 5432
            assert directory == '/var/lib/postgresql/data'
            # Refuse to mutate an existing fixture: each execution needs a fresh container.
            cursor.execute("SELECT to_regnamespace('curriculum'), to_regnamespace('Learner')")
            assert cursor.fetchone() == (None, None), 'Use a fresh disposable container'
            print('Verified disposable PostgreSQL, loopback only, tmpfs storage; external HTTP blocked.', flush=True)
            cursor.execute('CREATE SCHEMA curriculum; CREATE SCHEMA "Learner"; CREATE SCHEMA "Coach"')
            cursor.execute('''CREATE TABLE curriculum.coaches (id varchar(255) PRIMARY KEY, name text, email text,
                status text DEFAULT 'active', staff_user_id bigint, staff_uuid uuid, staff_status text,
                coach_access_enabled boolean DEFAULT true, directory_visible boolean DEFAULT true)''')
            cursor.execute('''CREATE TABLE "Learner".learners (id integer PRIMARY KEY, full_name text, email text,
                coach_id varchar(255) REFERENCES curriculum.coaches(id))''')
            cursor.execute("INSERT INTO curriculum.coaches (id,name,email) VALUES ('coach-synthetic','Synthetic coach','canonical@example.invalid')")
            cursor.execute("INSERT INTO \"Learner\".learners VALUES (248,'Synthetic learner','learner@example.invalid','coach-synthetic')")
            cursor.execute('''CREATE TABLE curriculum.review_templates (
                id varchar(128) PRIMARY KEY, programme_id varchar(255), name text,
                deleted_at timestamp, updated_at timestamp DEFAULT current_timestamp)''')
            cursor.execute("INSERT INTO curriculum.review_templates (id,programme_id,name) VALUES ('REV-SYNTHETIC','PROGRAMME-SYNTHETIC','Synthetic coaching')")
        from coach_api.models import CoachCalendarEvent, CoachCalendarSequence
        with connection.schema_editor() as editor:
            editor.create_model(CoachCalendarEvent)
            editor.create_model(CoachCalendarSequence)
        from curriculum_api.review_management.infrastructure.instance_schema import provision_review_instance_tables
        provision_review_instance_tables()
        with connection.cursor() as cursor:
            # Mirror the verified canonical columns and their actual FK constraints.
            cursor.execute('''ALTER TABLE "Learner".coach_calendar_event
                ALTER COLUMN review_instance_id DROP NOT NULL,
                ALTER COLUMN review_template_id DROP NOT NULL,
                ADD CONSTRAINT coach_calendar_review_instance_fk FOREIGN KEY (review_instance_id)
                    REFERENCES curriculum.review_instances(id) ON UPDATE RESTRICT ON DELETE RESTRICT,
                ADD CONSTRAINT coach_calendar_review_template_fk FOREIGN KEY (review_template_id)
                    REFERENCES curriculum.review_templates(id) ON UPDATE RESTRICT ON DELETE RESTRICT,
                ADD CONSTRAINT coach_calendar_event_learner_fk FOREIGN KEY (learner_id)
                    REFERENCES "Learner".learners(id) ON DELETE RESTRICT''')
            cursor.execute('''ALTER TABLE curriculum.review_instances
                ADD CONSTRAINT synthetic_occurrence_unique UNIQUE (review_template_id,learner_id,occurrence_number),
                ADD CONSTRAINT synthetic_calendar_fk FOREIGN KEY (calendar_event_id) REFERENCES "Learner".coach_calendar_event(id)''')
        result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromName(
            'coach_api.test_calendar_review_links_postgres'))
        connections.close_all()
        return not result.wasSuccessful()


if __name__ == '__main__':
    raise SystemExit(main())
