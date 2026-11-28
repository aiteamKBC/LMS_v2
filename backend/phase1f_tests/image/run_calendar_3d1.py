"""Run the preserved 482-case baseline and focused 3D.1 cases in existing isolation."""
import ast
import copy
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_calendar_3a as runner


def main():
    root = runner.run_import_smoke.BACKEND.parent
    source = Path(__file__).with_name('calendar_3c5_manifest.json')
    prior = json.loads(source.read_text(encoding='utf-8'))
    groups = copy.deepcopy(prior['groups'])
    assert len({case for group in groups for case in group['test_ids']}) == 482
    module = 'curriculum_api.catalogue.tests.calendar_integration_3d1_postgresql'
    path = 'backend/' + module.replace('.', '/') + '.py'
    tree = ast.parse((root/path).read_text())
    ids = [module+'.'+cls.name+'.'+method.name for cls in tree.body if isinstance(cls,ast.ClassDef)
           for method in cls.body if isinstance(method,ast.FunctionDef) and method.name.startswith('test_')]
    groups.append(dict(key='calendar_integration_3d1_postgresql',module=module,path=path,mode='postgresql',memberships=['batch3d1'],test_ids=ids))
    for group in groups:
        group['sha256'] = hashlib.sha256((root/group['path']).read_bytes()).hexdigest()
    runner.run_import_smoke.TARGETS.extend(g['module'] for g in groups)
    runner.run_import_smoke.TARGETS.extend(['curriculum_api.teams_directory','curriculum_api.teams_imported_meeting_edit','curriculum_api.teams_calendar_actions','curriculum_api.study_weeks'])
    runner.EXTRA_SOURCE_FILES = ('curriculum_api/urls.py','curriculum_api/catalogue/tests/tests_delivery_calendars.py')
    runner.RUNTIME = Path(__file__).with_name('calendar_3b_runtime.py')
    runner.MANIFEST = Path(__file__).with_name('calendar_3d1_manifest.json')
    previous = json.loads(runner.MANIFEST.read_text()) if runner.MANIFEST.exists() else {}
    manifest = dict(baseline_manifest=source.name, baseline_test_count=482,
                    baseline_sha256=hashlib.sha256(source.read_bytes()).hexdigest(), groups=groups,
                    snapshot_sha256=prior['snapshot_sha256'], results=previous.get('results',{}), runs=previous.get('runs',[]))
    runner.MANIFEST.write_text(json.dumps(manifest,indent=2)+'\n',encoding='utf-8')
    return runner.main()


if __name__ == '__main__':
    raise SystemExit(main())
