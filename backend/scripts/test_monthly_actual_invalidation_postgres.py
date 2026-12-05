"""Run Monthly Actual storage/events in a fresh loopback-only PostgreSQL."""
import json
import os
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import psycopg
from psycopg import sql


ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / 'backend'
QA_ROOT = ROOT / '.qa-tmp'
sys.path.insert(0, str(BACKEND))
SUITES = [
    'learner_api.test_monthly_actual_storage_postgres.MonthlyActualStoragePostgresTests',
    'learner_api.test_monthly_actual_events_postgres.MonthlyActualEventPostgresTests',
]


def main():
    configured = os.environ.get('LMS_TEST_PG_BIN', '').strip()
    binaries = (Path(configured) if configured else
                Path(tempfile.gettempdir()) / 'lms-ksb-pg16/portable-tar/pgsql/bin')
    for name in ('initdb.exe', 'pg_ctl.exe'):
        if not (binaries / name).is_file():
            raise RuntimeError(f'Local PostgreSQL binary is unavailable: {binaries / name}')
    QA_ROOT.mkdir(exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix='la09c_monthly_actual_', dir=QA_ROOT)).resolve()
    if not root.is_relative_to(QA_ROOT.resolve()):
        raise RuntimeError('Disposable PostgreSQL directory escaped .qa-tmp.')
    directory = root / 'data'
    database = f'monthly_actual_test_{root.name.rsplit("_", 1)[-1].lower()}'
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        port = listener.getsockname()[1]

    def control(*args):
        with (root / 'control.log').open('a', encoding='utf-8') as log:
            return subprocess.run(
                [str(binaries / 'pg_ctl.exe'), '-D', str(directory), *args],
                check=False, stdin=subprocess.DEVNULL, stdout=log,
                stderr=subprocess.STDOUT, timeout=30,
            ).returncode

    started = False
    try:
        subprocess.run([
            str(binaries / 'initdb.exe'), '-D', str(directory), '-U', 'postgres',
            '--auth=trust', '--encoding=UTF8', '--no-locale',
        ], check=True, capture_output=True, timeout=45)
        started = True
        if control('-l', str(root / 'postgres.log'), '-o',
                   f'-h 127.0.0.1 -p {port}', '-w', '-t', '20', 'start'):
            raise RuntimeError('Isolated PostgreSQL startup failed.')
        admin = {'host': '127.0.0.1', 'port': port, 'dbname': 'postgres',
                 'user': 'postgres', 'password': ''}
        with psycopg.connect(**admin, autocommit=True) as connection:
            connection.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(database)))
        config = {**admin, 'dbname': database, 'data_directory': str(directory)}
        with psycopg.connect(**{key: config[key] for key in
                              ('host', 'port', 'dbname', 'user', 'password')}) as connection:
            actual = connection.execute('''SELECT host(inet_server_addr()),inet_server_port(),
                current_database(),current_setting('data_directory'),
                current_setting('neon.branch_id',true)''').fetchone()
            if (actual[:3] != ('127.0.0.1', port, database)
                    or Path(actual[3]).resolve() != directory or actual[4] is not None):
                raise RuntimeError('PostgreSQL isolation proof failed before Django import.')
        config_path = root / 'connection.json'
        config_path.write_text(json.dumps(config), encoding='utf-8')
        os.environ['RUN_MONTHLY_ACTUAL_STORAGE_TESTS'] = '1'
        os.environ['MONTHLY_ACTUAL_TEST_CONNECTION_FILE'] = str(config_path)
        print(f'ISOLATION host=127.0.0.1 port={port} database={database} '
              f'data_directory={directory} neon.branch_id=<empty>')
        suite = unittest.defaultTestLoader.loadTestsFromNames(SUITES)
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        print(f'COUNTS run={result.testsRun} failures={len(result.failures)} '
              f'errors={len(result.errors)} skipped={len(result.skipped)}')
        return int(not result.wasSuccessful())
    finally:
        os.environ.pop('RUN_MONTHLY_ACTUAL_STORAGE_TESTS', None)
        os.environ.pop('MONTHLY_ACTUAL_TEST_CONNECTION_FILE', None)
        if started and control('-m', 'fast', '-w', '-t', '20', 'stop'):
            raise RuntimeError(f'Could not stop disposable cluster: {root}')
        print('Stopped isolated test artifacts:', root)


if __name__ == '__main__':
    raise SystemExit(main())
