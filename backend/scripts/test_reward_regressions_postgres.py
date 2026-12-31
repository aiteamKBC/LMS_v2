"""Reward and installer regressions in a freshly initialized synthetic cluster."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import uuid

import psycopg
from psycopg import sql
import test_source_activity_ksbs_postgres as isolated

BACKEND = Path(__file__).resolve().parents[1]


def run(config):
    output = Path(tempfile.mkdtemp(prefix='lms_rewards_results_'))
    results = []
    fixture = BACKEND / 'mobile_integration_tests/synthetic-summary-fixture.json'
    original_fixture = fixture.read_bytes()
    try:
        for module in ('test_postgres_rewards.py', 'test_install_commands.py'):
            name = 'kbc_rewards_test_' + uuid.uuid4().hex[:12]
            with psycopg.connect(**config, autocommit=True) as db:
                identity = db.execute("SELECT current_setting('neon.branch_id',true)").fetchone()
                if identity[0] is not None:
                    raise RuntimeError('Shared Neon databases are forbidden for this runner')
                db.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
            connection_file = output / (module + '.connection.json')
            connection_file.write_text(json.dumps({**config, 'dbname': name, 'password': ''}))
            with (output / (module + '.log')).open('w') as log:
                completed = subprocess.run(
                    [sys.executable, '-B', str(BACKEND / 'mobile_integration_tests' / module)],
                    env={**os.environ, 'KBC_REWARDS_TEST_CONNECTION_FILE': str(connection_file)},
                    cwd=BACKEND.parent, stdout=log, stderr=subprocess.STDOUT, timeout=180,
                )
            results.append({'module': module, 'exit_code': completed.returncode})
            print(module, 'PASS' if completed.returncode == 0 else 'FAIL', flush=True)
    finally:
        # This suite exports a synthetic contract example with current timestamps.
        # Restore the exact incoming bytes, including any pre-existing local edits.
        fixture.write_bytes(original_fixture)
        (output / 'results.json').write_text(json.dumps(results, indent=2))
        print('Reward regression artifacts:', output, flush=True)
    return all(result['exit_code'] == 0 for result in results) and len(results) == 2


if __name__ == '__main__':
    isolated.run = run
    raise SystemExit(isolated.main())
