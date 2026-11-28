"""Batch 3B: exact prior 252 IDs plus focused cases, using isolated local images."""
import ast
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_calendar_3a as runner


def main():
    source = Path(__file__).with_name('calendar_selection_safety_manifest.json')
    previous = json.loads(source.read_text(encoding='utf-8'))
    root = runner.run_import_smoke.BACKEND.parent
    groups = previous['groups']
    assert sum(len(g['test_ids']) for g in groups) == 252
    manifest = {'baseline_manifest': source.name, 'baseline_sha256': hashlib.sha256(source.read_bytes()).hexdigest(),
                'baseline_test_count': 252, 'groups': groups, 'snapshot_sha256': previous['snapshot_sha256'],
                'results': {}, 'runs': []}
    for name, mode in [('test_module_holiday_decisions_standalone', 'standalone'),
                       ('module_calendar_postgresql', 'postgresql'),
                       ('module_calendar_persistence_postgresql', 'postgresql'),
                       ('module_calendar_consumers_postgresql', 'postgresql'),
                       ('curriculum_api.meetings.tests.test_calendar_actions_no_db', 'db-free'),
                       ('curriculum_api.meetings.tests.test_teams_imported_meeting_edit_no_db', 'db-free'),
                       ('curriculum_api.meetings.tests.test_teams_imported_meeting_edit_http', 'db-free')]:
        module = name if name.startswith('curriculum_api.') else 'curriculum_api.catalogue.tests.' + name
        relative = 'backend/' + module.replace('.', '/') + '.py'
        tree = ast.parse((root / relative).read_text(encoding='utf-8'))
        ids = [module + '.' + cls.name + '.' + method.name for cls in tree.body if isinstance(cls, ast.ClassDef)
               for method in cls.body if isinstance(method, ast.FunctionDef) and method.name.startswith('test_')]
        groups.append(dict(process_isolation=module.startswith('curriculum_api.meetings.tests.'), key=name, path=relative, module=module, mode=mode, memberships=['batch3b'], test_ids=ids))
    for group in groups:
        group['sha256'] = hashlib.sha256((root / group['path']).read_bytes()).hexdigest()
    # Some historical test fixtures are imported lazily by other selected cases.
    # Include their source in the sanitized bundle; execute only selected IDs.
    runner.run_import_smoke.TARGETS.extend(g['module'] for g in groups)
    runner.run_import_smoke.TARGETS.extend(['curriculum_api.teams_directory','curriculum_api.teams_imported_meeting_edit','curriculum_api.teams_calendar_actions'])
    runner.EXTRA_SOURCE_FILES = ('curriculum_api/urls.py',)
    runner.RUNTIME = Path(__file__).with_name('calendar_3b_runtime.py')
    runner.MANIFEST = Path(__file__).with_name('calendar_3b_manifest.json')
    if runner.MANIFEST.exists():
        old = json.loads(runner.MANIFEST.read_text(encoding='utf-8'))
        manifest['runs'], manifest['results'] = old.get('runs', []), old.get('results', {})
    runner.MANIFEST.write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
    return runner.main()


if __name__ == '__main__':
    raise SystemExit(main())
