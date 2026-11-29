"""Batch 3C: preserve the exact 424 prior IDs and add focused synthetic tests."""
import ast
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_calendar_3a as runner


def main():
    root = runner.run_import_smoke.BACKEND.parent
    source = Path(__file__).with_name('calendar_3b_manifest.json')
    prior = json.loads(source.read_text(encoding='utf-8'))
    groups = prior['groups']
    assert sum(len(g['test_ids']) for g in groups) == 424
    for name, mode in [('test_international_holidays_standalone','standalone'),
                       ('test_calendarific_provider_no_db','db-free'),
                       ('country_calendar_sync_postgresql','postgresql')]:
        module='curriculum_api.catalogue.tests.'+name
        relative='backend/'+module.replace('.','/')+'.py'
        path=root/relative
        if not path.exists():
            raise RuntimeError('Missing approved test module: '+relative)
        tree=ast.parse(path.read_text(encoding='utf-8'))
        ids=[module+'.'+cls.name+'.'+method.name for cls in tree.body if isinstance(cls,ast.ClassDef)
             for method in cls.body if isinstance(method,ast.FunctionDef) and method.name.startswith('test_')]
        groups.append(dict(key=name,path=relative,module=module,mode=mode,memberships=['batch3c'],test_ids=ids))
    for group in groups:
        group['sha256']=hashlib.sha256((root/group['path']).read_bytes()).hexdigest()
    runner.run_import_smoke.TARGETS.extend(g['module'] for g in groups)
    runner.run_import_smoke.TARGETS.extend(['curriculum_api.teams_directory','curriculum_api.teams_imported_meeting_edit','curriculum_api.teams_calendar_actions'])
    runner.EXTRA_SOURCE_FILES=('curriculum_api/urls.py','curriculum_api/catalogue/tests/tests_delivery_calendars.py')
    runner.RUNTIME=Path(__file__).with_name('calendar_3b_runtime.py')
    runner.MANIFEST=Path(__file__).with_name('calendar_3c_manifest.json')
    previous=json.loads(runner.MANIFEST.read_text()) if runner.MANIFEST.exists() else {}
    manifest=dict(baseline_manifest=source.name,baseline_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                  baseline_test_count=424,groups=groups,snapshot_sha256=prior['snapshot_sha256'],
                  results=previous.get('results',{}),runs=previous.get('runs',[]))
    runner.MANIFEST.write_text(json.dumps(manifest,indent=2)+'\n',encoding='utf-8')
    return runner.main()


if __name__ == '__main__':
    raise SystemExit(main())
