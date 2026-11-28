"""Host orchestrator: prove Docker isolation before initdb or Django startup."""
import io
import argparse
import copy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import time
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_import_smoke

MANIFEST = Path(__file__).with_name('calendar_3a_regression_manifest.json')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--group', action='append', default=[])
    parser.add_argument('--case', action='append', default=[], help='Exact reviewed test ID for focused diagnosis')
    args = parser.parse_args()
    manifest = json.loads(MANIFEST.read_text(encoding='utf-8'))
    if 'runs' not in manifest:
        manifest['runs'] = []
        if 'last_run_started_utc' in manifest:
            manifest['runs'].append(copy.deepcopy({k: manifest.get(k) for k in (
                'last_run_started_utc', 'last_run_finished_utc', 'docker_networks_before',
                'docker_networks_after', 'network_identity_unchanged', 'results')}))
    groups = [g for g in manifest['groups'] if not args.group or g['key'] in args.group]
    assert groups and (not args.group or {g['key'] for g in groups} == set(args.group))
    if args.case:
        available = {case for group in groups for case in group['test_ids']}
        assert set(args.case) <= available, 'Unknown or unauthorized case'
        groups = [dict(group, test_ids=[case for case in group['test_ids'] if case in args.case]) for group in groups]
        groups = [group for group in groups if group['test_ids']]
    ids = [case for group in groups for case in group['test_ids']]
    assert len(ids) == len(set(ids)), 'Duplicate test selection'
    for group in groups:
        path = run_import_smoke.BACKEND.parent / group['path']
        assert hashlib.sha256(path.read_bytes()).hexdigest() == group['sha256'], group['path']
    for relative, expected in manifest['snapshot_sha256'].items():
        assert hashlib.sha256((run_import_smoke.BACKEND.parent / relative).read_bytes()).hexdigest() == expected, relative
    # Resolve only selected test imports; never run broad test discovery.
    run_import_smoke.TARGETS.extend([g['module'] for g in groups] + ['curriculum_api.calendar_endpoints'])
    payload = io.BytesIO(run_import_smoke.bundle())
    with tarfile.open(fileobj=payload, mode='a') as archive:
        # These source-only oracles are read dynamically, outside import AST edges.
        for folder in ('curriculum_api/catalogue/tests/parity', 'curriculum_api/catalogue/tests/fixtures'):
            for path in (run_import_smoke.BACKEND / folder).rglob('*'):
                if path.is_file() and path.suffix in ('.py', '.json'):
                    archive.add(path, arcname='phase1f/backend/' + path.relative_to(run_import_smoke.BACKEND).as_posix())
        archive.add(globals().get('RUNTIME', Path(__file__).with_name('calendar_3a_runtime.py')), arcname='phase1f/calendar_3a_runtime.py')
        for relative in globals().get('EXTRA_SOURCE_FILES', ()):
            archive.add(run_import_smoke.BACKEND / relative, arcname='phase1f/backend/' + relative)
        runtime_manifest = json.dumps(manifest | {'groups': groups}).encode()
        member = tarfile.TarInfo('phase1f/calendar_3a_regression_manifest.json')
        member.size = len(runtime_manifest)
        archive.addfile(member, io.BytesIO(runtime_manifest))
    # Inspect the completed bundle before any container creation.
    with tarfile.open(fileobj=io.BytesIO(payload.getvalue())) as archive:
        # Existing import bundle contains this schema-definition resource for
        # source guards. It is never executed by the selected calendar tests.
        sql_resource = 'phase1f/backend/curriculum_api/catalogue/infrastructure/free_course_storage.sql'
        unexpected = [m.name for m in archive if not (m.isfile() and
                   (Path(m.name).suffix in ('.py', '.json') or m.name == sql_resource)
                   and '.env' not in m.name and '..' not in Path(m.name).parts)]
        assert not unexpected, ('Unexpected bundle members', unexpected[:5])
    suffix = uuid.uuid4().hex[:10]
    pg, app = 'lms-calendar-3a-pg-' + suffix, 'lms-calendar-3a-app-' + suffix
    created = []
    def docker(*args, **kwargs):
        return subprocess.run(['docker', *args], check=True, **kwargs)
    def network_metadata():
        ids = docker('network', 'ls', '-q', capture_output=True, text=True).stdout.split()
        return [dict(id=n['Id'], name=n['Name'], driver=n['Driver'], internal=n['Internal'])
                for n in json.loads(docker('network', 'inspect', *ids, capture_output=True, text=True).stdout)]
    before_networks = network_metadata()
    manifest['last_run_started_utc'] = datetime.now(timezone.utc).isoformat()
    manifest['docker_networks_before'] = before_networks
    for group in groups:
        manifest['results'].pop(group['key'], None)
    def run_groups(mode, memberships=None, exclude_memberships=()):
        selected = [g for g in groups if g['mode'] == mode and
                    (memberships is None or bool(set(g['memberships']) & set(memberships))) and
                    not set(g['memberships']) & set(exclude_memberships)]
        if not selected:
            return False
        result = subprocess.run(['docker', 'exec', app, 'python', '-I', '-B',
            '/tmp/phase1f/calendar_3a_runtime.py', *[g['key'] for g in selected]],
            capture_output=True, text=True, encoding='utf-8', errors='replace')
        for line in result.stdout.splitlines():
            if line.startswith('CALENDAR_GROUP_RESULT '):
                record = json.loads(line.removeprefix('CALENDAR_GROUP_RESULT '))
                manifest['results'][record['group']] = record
                print(json.dumps({k: v for k, v in record.items() if k != 'cases'}), flush=True)
            else:
                print(line, flush=True)
        print(result.stderr, flush=True)
        return bool(result.returncode)
    try:
        # Fail if an image is absent: no implicit image pull/download is allowed.
        for image in ('postgres:18.3-bookworm', 'lms-phase1f-python:3.14.3'):
            docker('image', 'inspect', image, stdout=subprocess.DEVNULL)
        docker('run', '-d', '--name', pg, '--network', 'none', '--tmpfs', '/var/lib/postgresql',
               '--tmpfs', '/var/run/postgresql', '--entrypoint', 'sleep', 'postgres:18.3-bookworm', 'infinity')
        created.append(pg)
        docker('run', '-d', '--name', app, '--network', 'container:' + pg, '--read-only', '--tmpfs', '/tmp',
               '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges', '--entrypoint', 'sleep', 'lms-phase1f-python:3.14.3', 'infinity')
        created.append(app)
        info = json.loads(docker('inspect', pg, app, capture_output=True, text=True).stdout)
        assert info[0]['HostConfig']['NetworkMode'] == 'none'
        assert info[1]['HostConfig']['NetworkMode'] in ('container:' + pg, 'container:' + info[0]['Id'])
        for item in info:
            assert not item['Mounts'] and not item['HostConfig']['PortBindings']
            assert not item['HostConfig']['Binds'] and not item['HostConfig']['Privileged']
            assert not any(k in v.split('=', 1)[0] for v in item['Config']['Env']
                           for k in ('NEW_ENDPOINT_URL', 'DATABASE_URL', 'API_KEY', 'TOKEN'))
            print(item['Name'], 'network=', item['HostConfig']['NetworkMode'], 'mounts=0 ports=0', flush=True)
        docker('exec', '-i', app, 'python', '-I', '-B', '-', input=b"import socket,pathlib; assert [n for _,n in socket.if_nameindex()]==['lo']; assert len(pathlib.Path('/proc/net/route').read_text().splitlines())==1; print('Isolation PASS before database creation/Django')")
        docker('exec', '-i', app, 'tar', '-xf', '-', '-C', '/tmp', input=payload.getvalue())
        proof = dict(postgres_name=pg, postgres_id=info[0]['Id'], application_name=app,
                     network_none=True, shared_postgres_namespace=True, host_mounts=[], published_ports=[],
                     external_urls=False, preexisting_volumes=False, source_bundle_sanitized=True)
        docker('exec', '-i', app, 'python', '-I', '-B', '-c',
               "import pathlib,sys; pathlib.Path('/tmp/phase1f/isolation_identity.json').write_text(sys.stdin.read())",
               input=json.dumps(proof).encode())
        manifest['isolation_proof'] = proof
        failures = run_groups('standalone')
        failures |= run_groups('db-free', ['batch1_db_free'])
        failures |= run_groups('db-free', exclude_memberships=['batch1_db_free'])
        if not any(g['mode'] == 'postgresql' for g in groups):
            return int(failures)
        docker('exec', '-d', '-e', 'POSTGRES_PASSWORD=phase1f-synthetic', '-e', 'POSTGRES_DB=phase1f', pg,
               'docker-entrypoint.sh', 'postgres', '-c', 'listen_addresses=127.0.0.1')
        for _ in range(30):
            result = subprocess.run(['docker', 'exec', pg, 'pg_isready', '-h', '127.0.0.1', '-U', 'postgres', '-d', 'phase1f'], capture_output=True)
            if not result.returncode:
                break
            time.sleep(1)
        else:
            raise RuntimeError('Disposable PostgreSQL unavailable')
        failures |= run_groups('postgresql')
        return int(failures)
    finally:
        for name in reversed(created):
            docker('rm', '-f', name)
        manifest['docker_networks_after'] = network_metadata()
        manifest['network_identity_unchanged'] = manifest['docker_networks_after'] == before_networks
        manifest['last_run_finished_utc'] = datetime.now(timezone.utc).isoformat()
        manifest['runs'].append({k: manifest.get(k) for k in (
            'last_run_started_utc', 'last_run_finished_utc', 'docker_networks_before',
            'docker_networks_after', 'network_identity_unchanged') } | {
                'groups': [g['key'] for g in groups],
                'selected_test_ids': [case for group in groups for case in group['test_ids']],
                'results': {g['key']: manifest['results'].get(g['key']) for g in groups}})
        MANIFEST.write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8', newline='\n')


if __name__ == '__main__':
    raise SystemExit(main())
