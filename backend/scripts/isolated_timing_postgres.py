"""Create a disposable, loopback-only PostgreSQL cluster for timing tests."""
import atexit
import os
from pathlib import Path
import socket
import subprocess
import tempfile


def start(binary_directory):
    import psycopg
    binaries = Path(binary_directory).resolve(strict=True)
    suffix = '.exe' if os.name == 'nt' else ''
    pg_ctl, initdb = [str((binaries / (name+suffix)).resolve(strict=True)) for name in ('pg_ctl', 'initdb')]
    root = Path(tempfile.mkdtemp(prefix='lms-weekly-reading-tests-')).resolve()
    data = root / 'data'
    options = {'creationflags': subprocess.CREATE_NO_WINDOW} if os.name == 'nt' else {}
    subprocess.run([initdb, '-D', str(data), '-U', 'timing_fixture', '-A', 'trust', '--no-locale', '-E', 'UTF8'],
                   check=True, capture_output=True, **options)
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        port = listener.getsockname()[1]
    # Windows postgres can inherit pg_ctl's pipe handles; use a real file so
    # communicate() does not wait for the long-lived server to close a pipe.
    with (root/'control.log').open('wb') as log:
        subprocess.run([pg_ctl, '-D', str(data), '-l', str(root/'postgres.log'),
                        '-o', f'-h 127.0.0.1 -p {port} -F', '-w', 'start'], check=True,
                       stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, **options)
    def stop():
        subprocess.run([pg_ctl, '-D', str(data), '-m', 'fast', '-w', 'stop'], capture_output=True, **options)
    atexit.register(stop)
    with psycopg.connect(host='127.0.0.1', port=port, user='timing_fixture', dbname='postgres', autocommit=True) as db:
        assert Path(db.execute('SHOW data_directory').fetchone()[0]).resolve() == data
        assert db.execute('SHOW listen_addresses').fetchone()[0] == '127.0.0.1'
        assert db.execute('SELECT current_user').fetchone()[0] == 'timing_fixture'
        db.execute('CREATE DATABASE test_studio_timing')
    print('Verified fresh disposable loopback cluster; synthetic test_studio_timing only; no deployment settings.')
    return port
