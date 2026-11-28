"""Preserve every 455 baseline ID; execute approved 3C.5 additions in isolation."""
import ast
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_calendar_3a as runner


def main():
    root = runner.run_import_smoke.BACKEND.parent
    source = Path(__file__).with_name('calendar_3c_manifest.json')
    prior = json.loads(source.read_text(encoding='utf-8'))
    groups = prior['groups']
    baseline = {case for group in groups for case in group['test_ids']}
    assert len(baseline) == 455
    module = 'curriculum_api.catalogue.tests.country_calendar_operational_postgresql'
    groups.append(dict(key='country_calendar_operational_postgresql',module=module,
                       path='backend/'+module.replace('.','/')+'.py',mode='postgresql',memberships=['batch3c5'],test_ids=[]))
    for group in groups:
        path = root/group['path']
        if group['key'] in ('test_international_holidays_standalone','country_calendar_operational_postgresql'):
            tree = ast.parse(path.read_text(encoding='utf-8'))
            group['test_ids'] = [group['module']+'.'+cls.name+'.'+method.name
                                 for cls in tree.body if isinstance(cls,ast.ClassDef)
                                 for method in cls.body if isinstance(method,ast.FunctionDef) and method.name.startswith('test_')]
        group['sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
    assert baseline <= {case for group in groups for case in group['test_ids']}
    runner.run_import_smoke.TARGETS.extend(g['module'] for g in groups)
    runner.run_import_smoke.TARGETS.extend(['curriculum_api.teams_directory','curriculum_api.teams_imported_meeting_edit','curriculum_api.teams_calendar_actions'])
    runner.EXTRA_SOURCE_FILES = ('curriculum_api/urls.py','curriculum_api/catalogue/tests/tests_delivery_calendars.py')
    runner.RUNTIME = Path(__file__).with_name('calendar_3b_runtime.py')
    runner.MANIFEST = Path(__file__).with_name('calendar_3c5_manifest.json')
    previous = json.loads(runner.MANIFEST.read_text()) if runner.MANIFEST.exists() else {}
    manifest = dict(baseline_manifest=source.name,baseline_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                    baseline_test_count=455,groups=groups,snapshot_sha256=prior['snapshot_sha256'],
                    results=previous.get('results',{}),runs=previous.get('runs',[]))
    runner.MANIFEST.write_text(json.dumps(manifest,indent=2)+'\n',encoding='utf-8')
    return runner.main()


if __name__ == '__main__':
    raise SystemExit(main())
