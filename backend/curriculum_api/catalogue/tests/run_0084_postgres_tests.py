"""Rehearse 0084 ONLY on an empty verified disposable PostgreSQL database.

No project settings, .env, application startup, or existing database migrations.
Connection-file fields match quiz_api/run_history_postgres_tests.py.
"""
import argparse
import json
from pathlib import Path
import socket
import sys
import unittest
from unittest.mock import patch


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--connection-file', required=True, type=Path)
    cfg = json.loads(parser.parse_args().connection_file.read_text(encoding='utf-8-sig'))
    if cfg['host'] != '127.0.0.1' or not cfg['dbname'].startswith('quiz_safety_test_'):
        raise RuntimeError('Disposable local database required.')
    import psycopg
    with psycopg.connect(**{k: cfg[k] for k in ('host','port','dbname','user','password')},
                          options='-c default_transaction_read_only=on') as conn, conn.cursor() as cur:
        cur.execute("SELECT current_database(),host(inet_server_addr()),inet_server_port(),current_setting('data_directory')")
        name,host,port,directory = cur.fetchone()
        if (name,host,port)!=(cfg['dbname'],cfg['host'],cfg['port']) or Path(directory).resolve()!=Path(cfg['data_directory']).resolve():
            raise RuntimeError('Actual local database identity mismatch.')
        cur.execute("SELECT count(*) FROM information_schema.tables WHERE table_schema NOT IN ('pg_catalog','information_schema')")
        if cur.fetchone()[0]:
            raise RuntimeError('Refusing nonempty database; create a fresh disposable target.')
    sys.path.insert(0,str(Path(__file__).resolve().parents[3]))
    from django.conf import settings
    settings.configure(SECRET_KEY='isolated-0084-only',INSTALLED_APPS=[],DATABASES={
        'default': {'ENGINE':'django.db.backends.postgresql','NAME':cfg['dbname'],
                    'HOST':cfg['host'],'PORT':cfg['port'],'USER':cfg['user'],'PASSWORD':cfg['password'],
                    'OPTIONS':{'options':'-c statement_timeout=20000 -c lock_timeout=3000'}}})
    import django
    django.setup()
    from django.db import connections
    from curriculum_api.catalogue.tests.tests_0084_postgres import PrerequisiteMigrationTests
    with patch.object(socket.socket,'connect',side_effect=AssertionError('External services forbidden')):
        try:
            result=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(PrerequisiteMigrationTests))
        finally:
            connections.close_all()
    return not result.wasSuccessful()


if __name__=='__main__':
    raise SystemExit(main())
