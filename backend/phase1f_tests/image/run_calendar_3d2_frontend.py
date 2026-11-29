"""Copy sanitized frontend sources into a network-disabled temporary runtime."""
import hashlib
import time
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import uuid

ROOT = Path(__file__).resolve().parents[3] / 'frontend'
NAME = 'lms-calendar-3d2-node-' + uuid.uuid4().hex[:10]


def main(*, manifest_path=None, commands_override=None):
    sys.stdout.reconfigure(encoding='utf-8',errors='replace')
    sys.stderr.reconfigure(encoding='utf-8',errors='replace')
    manifest_path = Path(manifest_path) if manifest_path is not None else Path(__file__).with_name('accelerated_completion_frontend_manifest.json')
    previous = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    prior_runs = previous.pop('prior_runs', [])
    if previous:
        prior_runs.append(previous)
    payload = io.BytesIO()
    with tarfile.open(fileobj=payload, mode='w') as archive:
        for relative in ('src', 'public', 'scripts', 'eslint-rules', 'index.html', 'package.json', 'package-lock.json',
                         'vite.config.ts', 'vitest.config.ts', 'tsconfig.json', 'tsconfig.app.json',
                         'tsconfig.node.json', 'tailwind.config.ts', 'postcss.config.ts', 'eslint.config.ts', 'vite-env.d.ts', 'auto-imports.d.ts'):
            source = ROOT / relative
            if not source.exists():
                continue
            paths = source.rglob('*') if source.is_dir() else [source]
            for path in paths:
                if path.is_file() and not any(part.startswith('.env') for part in path.parts):
                    archive.add(path, arcname='calendar-frontend/' + path.relative_to(ROOT).as_posix())
        # Static shared rules imported by the frontend; no backend environment.
        archive.add(ROOT.parent / 'backend/coach_api/journey_rules.json', arcname='backend/coach_api/journey_rules.json')
    def docker(*args, **kwargs):
        return subprocess.run(['docker', *args], check=True, **kwargs)
    def networks():
        ids = docker('network', 'ls', '-q', capture_output=True, text=True).stdout.split()
        return [dict(id=n['Id'], name=n['Name'], driver=n['Driver'], internal=n['Internal'])
                for n in json.loads(docker('network', 'inspect', *ids, capture_output=True, text=True).stdout)]
    before = networks()
    docker('image', 'inspect', 'lms-b3a-frontend:verification', stdout=subprocess.DEVNULL)
    print('FRONTEND NETWORKS BEFORE', json.dumps(before), flush=True)
    docker('run', '-d', '--name', NAME, '--network', 'none', '--read-only', '--tmpfs', '/tmp:exec',
           '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges', '--entrypoint', 'sleep',
           'lms-b3a-frontend:verification', 'infinity')
    try:
        info = json.loads(docker('inspect', NAME, capture_output=True, text=True).stdout)[0]
        assert info['HostConfig']['NetworkMode'] == 'none'
        assert not info['Mounts'] and not info['HostConfig']['PortBindings']
        docker('exec', NAME, 'node', '-e', "const fs=require('fs'); if(fs.readFileSync('/proc/net/route','utf8').trim().split('\\n').length!==1) throw Error('network'); console.log('Frontend isolation PASS; Node '+process.version)")
        docker('exec', '-i', NAME, 'tar', '-xf', '-', '-C', '/tmp', input=payload.getvalue())
        docker('exec', NAME, 'cp', '-a', '/work/node_modules', '/tmp/calendar-frontend/node_modules')
        commands = [
            ['npx', '--no-install', 'vitest', 'run', 'src/pages/curriculum/shared/entities/__tests__/deliveryCalendar.test.tsx',
             'src/pages/curriculum/shared/entities/__tests__/calendarIntegration3d1.test.tsx',
             'src/pages/curriculum/shared/entities/__tests__/moduleHolidayDecisions.test.tsx',
             'src/pages/curriculum/shared/entities/__tests__/calendarCountries.test.tsx',
             'src/pages/curriculum/shared/entities/__tests__/calendarSaveSafety.test.tsx',
             'src/lib/__tests__/countryCalendars.test.ts', 'src/pages/curriculum/shared/entities/__tests__/moduleCalendarWarnings.test.tsx', '--maxWorkers=1'],
            ['npx', '--no-install', 'vitest', 'run', 'src/pages/workspace/admin/database/__tests__',
             'src/lib/__tests__/routeAccess.test.ts', 'src/components/feature/__tests__/RequireAuth.test.tsx', '--maxWorkers=1'],
            ['npm', 'run', 'test:teams'], ['npm', 'run', 'type-check'], ['npm', 'run', 'build'],
            ['npx', '--no-install', 'eslint', 'src/pages/curriculum/shared/entities/DeliveryCalendarEditor.tsx',
             'src/lib/curriculumApi.ts', 'src/pages/curriculum/shared/entities/deliveryCalendar.ts', 'src/pages/curriculum/shared/entities/moduleForm.helpers.ts', 'src/pages/curriculum/module-builder/page.tsx', 'src/pages/curriculum/shared/entities/moduleForm.tsx',
             'src/pages/curriculum/shared/entities/calendarSaveSafety.ts', 'src/pages/curriculum/shared/entities/forms.tsx',
             'src/pages/workspace/admin/database', 'src/router/config.tsx', 'src/mocks/navigation.ts', '--max-warnings', '0'],
        ]
        if commands_override is not None:
            commands = commands_override
        if '--skip-teams' in sys.argv:
            commands = [command for command in commands if command != ['npm', 'run', 'test:teams']]
        outcomes = []
        for command in commands:
            print('COMMAND', ' '.join(command), flush=True)
            started = time.monotonic()
            result = subprocess.run(['docker', 'exec', '-e', 'NODE_OPTIONS=--max-old-space-size=4096', '-w', '/tmp/calendar-frontend', NAME, *command], capture_output=True, text=True, encoding='utf-8', errors='replace')
            print((result.stdout + result.stderr)[-6000:], flush=True)
            outcomes.append(dict(command=command, exit_code=result.returncode, duration_seconds=round(time.monotonic()-started,3), output=result.stdout+result.stderr))
        print('FRONTEND EXIT CODES', [r['exit_code'] for r in outcomes], flush=True)
        report = dict(bundle_sha256=hashlib.sha256(payload.getvalue()).hexdigest(), isolation=dict(network='none',mounts=[],ports=[]), networks_before=before, commands=outcomes,prior_runs=prior_runs)
        manifest_path.write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
        return int(any(r['exit_code'] for r in outcomes))
    finally:
        docker('rm', '-f', NAME)
        after = networks()
        print('FRONTEND NETWORKS AFTER', json.dumps(after), flush=True)
        assert [n for n in before if n['name']=='none'] == [n for n in after if n['name']=='none'], 'Isolation network changed'
        print('All network metadata unchanged:',before == after,flush=True)
        target = manifest_path
        if target.exists():
            result = json.loads(target.read_text(encoding='utf-8')); result['networks_after']=after; result['all_network_metadata_unchanged']=before==after
            target.write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')


if __name__ == '__main__':
    raise SystemExit(main())
