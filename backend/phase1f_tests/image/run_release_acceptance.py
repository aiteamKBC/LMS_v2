"""Exact approved acceptance selection; existing isolated local images only.

No application imports on the host, no credentials, dependency installation,
migrations, image acquisition, external network, or historical evidence writes.
"""
import argparse
import copy
import hashlib
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE))


def backend(profile, groups):
    import run_calendar_3a as runner
    from run_calendar_3d2 import deferred_import_closure

    selected = [group for group in profile['backend_groups'] if not groups or group['key'] in groups]
    assert selected and (not groups or {group['key'] for group in selected} == set(groups))
    for group in selected:
        assert hashlib.sha256((ROOT / group['path']).read_bytes()).hexdigest() == group['sha256'], group['path']
    modules = [group['module'] for group in selected]
    runner.run_import_smoke.TARGETS.extend(modules)
    runner.run_import_smoke.TARGETS.extend(deferred_import_closure(modules + [
        'curriculum_api.teams_directory', 'curriculum_api.teams_imported_meeting_edit',
        'curriculum_api.teams_calendar_actions', 'curriculum_api.study_weeks',
        'learner_api.training_plan_dashboard', 'learner_api.builder_activity_dates',
        'learner_api.personal_learning_reads', 'coach_api.weekly_learning',
        'learner_api.dashboard_weekly', 'learner_api.attendance_lectures']))
    runner.EXTRA_SOURCE_FILES = (
        'curriculum_api/urls.py', 'curriculum_api/catalogue/tests/tests_delivery_calendars.py',
        'coach_api/views.py', 'learner_api/personal_learning.py', 'phase1f_tests/image/calendar_3b_runtime.py')
    runner.RUNTIME = HERE / 'calendar_3d21_runtime.py'
    runner.MANIFEST = HERE / ('release_blockers_backend_focused.json' if groups else 'release_blockers_backend_final.json')
    previous = json.loads(runner.MANIFEST.read_text()) if runner.MANIFEST.exists() else {}
    manifest = dict(groups=copy.deepcopy(selected), snapshot_sha256=profile['snapshot_sha256'],
                    results={}, runs=previous.get('runs', []), exclusions=profile['exclusions'],
                    acceptance_profile_sha256=hashlib.sha256((HERE / 'architecture_acceptance_profile.json').read_bytes()).hexdigest())
    runner.MANIFEST.write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
    # The established orchestrator verifies namespace/route/aliases before initdb
    # or Django. Selection is already constrained by the reviewed profile.
    sys.argv = [sys.argv[0]]
    return runner.main()


def frontend(profile, files):
    import run_calendar_3d2_frontend as runner

    if files:
        allowed = {item for command in profile['frontend_commands'] for item in command if item.endswith(('.test.ts', '.test.tsx'))}
        assert set(files) <= allowed, 'Focused selection must be explicitly reviewed'
        commands = [['npx', '--no-install', 'vitest', 'run', *files, '--maxWorkers=1']]
    else:
        commands = profile['frontend_commands']
    target = HERE / ('release_blockers_frontend_focused.json' if files else 'release_blockers_frontend_final.json')
    return runner.main(manifest_path=target, commands_override=commands)


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--backend', action='store_true')
    mode.add_argument('--frontend', action='store_true')
    mode.add_argument('--static', action='store_true')
    parser.add_argument('--group', action='append', default=[])
    parser.add_argument('--frontend-file', action='append', default=[])
    args = parser.parse_args()
    assert not args.group or args.backend
    assert not args.frontend_file or args.frontend
    profile = json.loads((HERE / 'architecture_acceptance_profile.json').read_text())
    assert profile['schema_profile'] == 'normalized-calendar-v1'
    assert profile['migration_policy'] == 'forbidden'
    if args.backend:
        return backend(profile, args.group)
    if args.frontend:
        return frontend(profile, args.frontend_file)
    import check_release_acceptance
    return check_release_acceptance.main()


if __name__ == '__main__':
    raise SystemExit(main())
