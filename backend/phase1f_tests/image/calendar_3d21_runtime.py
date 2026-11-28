"""Existing isolation plus approved StudyWeeks CREATE-only fixture setup."""
import json
import os
from pathlib import Path
import re
import socket
import sys
import unittest

assert [name for _, name in socket.if_nameindex()] == ['lo']
assert len(Path('/proc/net/route').read_text().splitlines()) == 1
assert not any(key in os.environ for key in ('NEW_ENDPOINT_URL', 'DATABASE_URL', 'DJANGO_SETTINGS_MODULE'))

def no_environment_files(event, args):
    if event == 'open' and isinstance(args[0], (str, bytes)):
        assert not Path(os.fsdecode(args[0])).name.startswith('.env'), 'Environment-file access forbidden'
sys.addaudithook(no_environment_files)

if sys.argv[1:] == ['tests_study_weeks']:
    from django.db.backends.signals import connection_created
    from django.db.backends.utils import CursorWrapper

    sys._study_isolation_verified = False
    sys._study_allowed_ddl = set()
    proof = json.loads(Path('/tmp/phase1f/isolation_identity.json').read_text())
    assert proof['network_none'] and proof['shared_postgres_namespace']
    assert not proof['host_mounts'] and not proof['published_ports'] and not proof['preexisting_volumes']
    assert proof['source_bundle_sanitized'] and not proof['external_urls']
    assert proof['postgres_name'].startswith('lms-calendar-3a-pg-') and len(proof['postgres_id']) == 64

    def verify_database(sender, connection, **kwargs):
        values = connection.settings_dict
        assert (values['HOST'], str(values['PORT']), values['NAME'], values['USER']) == ('127.0.0.1','5432','phase1f','postgres')
        # Existing direct-driver guards are installed before the first connect.
        # Verify system identity before any application test SQL or fixture DDL.
        with connection.connection.cursor() as cursor:
            cursor.execute("SELECT current_database(),current_user,host(inet_server_addr()),inet_server_port(),current_setting('data_directory')")
            identity = cursor.fetchone()
        assert identity[:4] == ('phase1f','postgres','127.0.0.1',5432), identity
        assert identity[4].startswith('/var/lib/postgresql/'), identity
        sys._study_isolation_verified = True
        print('STUDY_DATABASE_IDENTITY ' + json.dumps(dict(alias=connection.alias,database=identity[0],role=identity[1],host=identity[2],port=identity[3],data_directory=identity[4],container=proof['postgres_name'])), flush=True)
    connection_created.connect(verify_database, weak=False)

    def protect_schema(original):
        def execute(self, sql, *args, **kwargs):
            text = str(sql).strip()
            assert sys._study_isolation_verified, 'Unverified database'
            if re.match(r'(ALTER|DROP|GRANT|REVOKE|TRUNCATE|DO|CALL|COPY)\b', text, re.I):
                raise RuntimeError('Unauthorized StudyWeeks database operation: ' + text.split()[0])
            if re.match(r'CREATE\b', text, re.I):
                assert text in {item.strip() for item in sys._study_allowed_ddl}, 'Unreviewed fixture DDL'
                assert re.match(r'CREATE (SCHEMA|TABLE|(?:UNIQUE )?INDEX)\b', text, re.I), text
            result = original(self, sql, *args, **kwargs)
            if re.match(r'CREATE\b', text, re.I):
                print('STUDY_DDL_EXECUTED ' + json.dumps(text), flush=True)
            return result
        return execute

    CursorWrapper.execute = protect_schema(CursorWrapper.execute)
    CursorWrapper.executemany = protect_schema(CursorWrapper.executemany)

    original_call = unittest.TestCase._callTestMethod
    def record_body(self, method):
        if '.StudyWeekPersistenceTests.' not in self.id():
            return original_call(self, method)
        completed = False
        print('STUDY_BODY_ENTER ' + self.id(), flush=True)
        try:
            result = original_call(self, method)
            completed = True
            return result
        finally:
            print('STUDY_BODY_RESULT ' + json.dumps(dict(id=self.id(),entered=True,returned_normally=completed)), flush=True)
    unittest.TestCase._callTestMethod = record_body

runtime = Path('/tmp/phase1f/backend/phase1f_tests/image/calendar_3b_runtime.py')
# Keep __file__ pointing at this entry point so process-isolated child groups
# also pass through these guards before any application initialization.
exec(compile(runtime.read_text(), str(runtime), 'exec'), globals())
