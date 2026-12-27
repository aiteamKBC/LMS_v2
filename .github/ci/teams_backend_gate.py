"""Run the existing Teams backend gate on an owned local PostgreSQL cluster.

The cluster is fresh, listens only on loopback, and is verified by both this
launcher and run_local_teams_tests. No application URL or credentials are used.
"""
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import uuid


ROOT = Path(__file__).resolve().parents[2]
FLAGS = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0


def pg_binary_directory():
    config = shutil.which('pg_config')
    if config:
        directory = Path(subprocess.check_output([config, '--bindir'], text=True).strip())
        if (directory / 'initdb').is_file() or (directory / 'initdb.exe').is_file():
            return directory
    for directory in sorted(Path('/usr/lib/postgresql').glob('*/bin'), reverse=True):
        if (directory / 'initdb').is_file():
            return directory
    raise RuntimeError('PostgreSQL binaries are required; no remote database fallback is permitted.')


def main():
    import psycopg
    from psycopg import sql

    binaries = pg_binary_directory()
    suffix = '.exe' if os.name == 'nt' else ''
    initdb, pg_ctl = binaries / ('initdb' + suffix), binaries / ('pg_ctl' + suffix)
    with tempfile.TemporaryDirectory(prefix='lms-teams-gate-') as temporary:
        folder = Path(temporary).resolve()
        data = folder / 'data'
        assert not data.exists()
        subprocess.run([str(initdb), '-D', str(data), '--username=lms_gate_runner',
                        '--auth=trust', '--encoding=UTF8', '--locale=C'], check=True,
                       stdout=subprocess.DEVNULL, creationflags=FLAGS)
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        cfg = {'host': '127.0.0.1', 'port': port, 'user': 'lms_gate_runner',
               'dbname': 'lms_gate_teams_' + uuid.uuid4().hex[:8]}
        started = False
        try:
            startup = subprocess.run([str(pg_ctl), '-D', str(data), '-l', str(folder / 'postgres.log'),
                            '-o', f'-h 127.0.0.1 -p {port} -k {folder}', '-w', 'start'],
                           stdout=subprocess.DEVNULL, creationflags=FLAGS)
            if startup.returncode:
                log = folder / 'postgres.log'
                if log.is_file():
                    print('\n'.join(log.read_text(errors='replace').splitlines()[-40:]), flush=True)
                startup.check_returncode()
            started = True
            owned_pid = (data / 'postmaster.pid').read_text().splitlines()[0]
            with psycopg.connect(host=cfg['host'], port=port, user=cfg['user'],
                                 dbname='postgres', autocommit=True) as conn:
                actual = conn.execute("SELECT current_database(),host(inet_server_addr()),"
                    "inet_server_port(),current_setting('data_directory')").fetchone()
                if (actual[:3] != ('postgres', '127.0.0.1', port)
                        or Path(actual[3]).resolve() != data):
                    raise RuntimeError('The actual server does not match the owned test cluster.')
                conn.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(cfg['dbname'])))
            config = folder / 'connection.json'
            config.write_text(json.dumps(cfg), encoding='utf-8')
            print('Running expanded Teams checks on a verified disposable local PostgreSQL cluster.', flush=True)
            return subprocess.run([sys.executable, '-m', 'curriculum_api.run_local_teams_tests',
                '--connection-file', str(config), '--data-directory', str(data)],
                cwd=ROOT / 'backend', creationflags=FLAGS).returncode
        finally:
            if started:
                if (data / 'postmaster.pid').read_text().splitlines()[0] != owned_pid:
                    raise RuntimeError('Cluster ownership changed; refusing to stop another process.')
                subprocess.run([str(pg_ctl), '-D', str(data), '-m', 'fast', '-w', 'stop'],
                               check=True, stdout=subprocess.DEVNULL, creationflags=FLAGS)
                print('Owned disposable PostgreSQL cluster stopped.', flush=True)


if __name__ == '__main__':
    raise SystemExit(main())
