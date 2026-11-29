"""Run the frozen 494-case baseline and inspected Batch 3D.2 cases in isolation."""
import ast
import copy
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import run_calendar_3a as runner


def deferred_import_closure(targets):
    """Static source inclusion only; never imports application modules on host."""
    pending=list(targets)
    found=set()
    while pending:
        module=pending.pop()
        path=runner.run_import_smoke.source(module)
        if module in found or not path.is_file():
            continue
        found.add(module)
        for node in ast.walk(ast.parse(path.read_text(encoding='utf-8-sig'))):
            if isinstance(node,ast.Import):
                pending.extend(alias.name for alias in node.names)
            elif isinstance(node,ast.ImportFrom):
                base=node.module or ''
                if node.level:
                    parts=module.split('.') if path.name=='__init__.py' else module.split('.')[:-1]
                    base='.'.join(parts[:len(parts)-node.level+1]+([base] if base else []))
                pending.extend([base]+[base+'.'+alias.name for alias in node.names])
    return sorted(found)


def main():
    root=runner.run_import_smoke.BACKEND.parent
    source=Path(__file__).with_name('calendar_3d1_manifest.json')
    prior=json.loads(source.read_text())
    groups=copy.deepcopy(prior['groups'])
    assert len({case for group in groups for case in group['test_ids']})==494
    modules=['curriculum_api.meetings.tests.calendar_safety_3d3_no_db',
        'curriculum_api.catalogue.tests.calendar_review_3d3_postgresql',
        'curriculum_api.meetings.tests.test_teams_imported_calendar_update_no_db',
        'learner_api.test_journal_sources_no_db', 'learner_api.test_planned_hours_protection_no_db',
        'learner_api.calendar_integration_3d2_postgresql',
        'learner_api.tests_builder_activity_dates','learner_api.test_weekly_json_null_no_db',
        'learner_api.test_weekly_optimization_no_db','learner_api.tests_learner_reading_weeks',
        'learner_api.test_dashboard_weekly_no_db','learner_api.test_response_cache_no_db',
        'coach_api.tests_weekly_learning', 'curriculum_api.catalogue.tests.tests_study_weeks']
    not_run=[]
    for module in modules:
        path='backend/'+module.replace('.','/')+'.py'
        tree=ast.parse((root/path).read_text())
        ids=[module+'.'+cls.name+'.'+method.name for cls in tree.body if isinstance(cls,ast.ClassDef)
             for method in cls.body if isinstance(method,ast.FunctionDef) and method.name.startswith('test_')]
        if module.endswith('.tests_study_weeks'):
            assert len(ids)==26
            migration=module+'.StudyWeekPersistenceTests.test_migration_refreshes_existing_read_views_and_preserves_legacy_rows'
            assert migration in ids
            ids.remove(migration)
            not_run.append(dict(id=migration,status='NOT RUN',reason='Outside approved scope: ALTER TABLE and migration execution'))
            private=module+'.StudyWeekPersistenceTests.test_saving_a_closure_preserves_existing_component_and_recording_ids'
            ids.remove(private)
            not_run.append(dict(id=private,status='DEFERRED',reason='Owner-approved separation: successful private closure persistence remains deferred; canonical Include and atomic rejection are tested separately'))
        groups.append(dict(key=module.rsplit('.',1)[-1],module=module,path=path,
            mode='postgresql' if module.endswith(('_postgresql','.tests_study_weeks')) else 'db-free',
            process_isolation=module.endswith('.tests_study_weeks'),memberships=['batch3d2'],test_ids=ids))
    for group in groups:
        group['sha256']=hashlib.sha256((root/group['path']).read_bytes()).hexdigest()
    runner.run_import_smoke.TARGETS.extend(g['module'] for g in groups)
    runner.run_import_smoke.TARGETS.extend(['curriculum_api.teams_directory','curriculum_api.teams_imported_meeting_edit','curriculum_api.teams_calendar_actions','curriculum_api.study_weeks'])
    runner.run_import_smoke.TARGETS.extend(['learner_api.training_plan_dashboard','learner_api.builder_activity_dates',
        'learner_api.personal_learning_reads','coach_api.weekly_learning','learner_api.dashboard_weekly'])
    runner.run_import_smoke.TARGETS.extend(deferred_import_closure(modules+[
        'learner_api.training_plan_dashboard','learner_api.builder_activity_dates','learner_api.personal_learning_reads',
        'coach_api.weekly_learning','learner_api.dashboard_weekly','learner_api.attendance_lectures']))
    runner.EXTRA_SOURCE_FILES=('curriculum_api/urls.py','curriculum_api/catalogue/tests/tests_delivery_calendars.py','coach_api/views.py','learner_api/personal_learning.py',
                               'phase1f_tests/image/calendar_3b_runtime.py')
    runner.RUNTIME=Path(__file__).with_name('calendar_3d21_runtime.py')
    runner.MANIFEST=Path(__file__).with_name('accelerated_completion_backend_manifest.json')
    previous=json.loads(runner.MANIFEST.read_text()) if runner.MANIFEST.exists() else {}
    manifest=dict(baseline_manifest=source.name,baseline_test_count=494,baseline_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),groups=groups,
                  snapshot_sha256=prior['snapshot_sha256'],results=previous.get('results',{}),runs=previous.get('runs',[]))
    historical=json.loads(Path(__file__).with_name('calendar_3d2_manifest.json').read_text())
    original_ids={case for group in historical['groups'] for case in group['test_ids']}
    current_ids={case for group in groups for case in group['test_ids']}
    assert len(original_ids)==657 and original_ids<=current_ids
    manifest['previous_657_preserved']=True
    manifest['not_run']=not_run
    manifest['previous_unsuccessful_ids']=[case['id'] for result in historical['results'].values()
        for case in result['cases'] if case['status'] in ('FAIL','ERROR')]
    runner.MANIFEST.write_text(json.dumps(manifest,indent=2)+'\n',encoding='utf-8')
    return runner.main()


if __name__=='__main__':
    raise SystemExit(main())
