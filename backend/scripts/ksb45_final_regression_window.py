"""Run the approved full regression gates before a guarded Dev correction."""
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone

from ksb45_dev_correction import ROOT, application_digest, require
from ksb45_isolated_execution import PACKAGE, source_paths, run
from ksb45_source_window import SourceWindow


def main():
    # Existing verified local binaries; each runner still proves its own fresh
    # cluster's actual data directory, loopback address and non-Neon identity.
    os.environ['LMS_TEST_PG_BIN'] = 'C:/Program Files/PostgreSQL/18/bin'
    gate_path = PACKAGE / 'reconciled-regression-gate.json'
    py = sys.executable
    no_db = [py, 'backend/scripts/test_ksb_closure_no_db.py']
    feature = ['learner_api.' + name for name in (
        'test_ksb_definition_links_no_db', 'test_canonical_ksb_domain_no_db',
        'test_reflection_ksb_review_no_db', 'test_reflection_writers_no_db',
        'test_monthly_submission_no_db', 'test_dashboard_monthly_no_db',
        'test_dashboard_training_no_db', 'test_monthly_actual_cache_no_db',
        'test_new_db_learner_writes_no_db', 'tests_module_shift_progress',
        'tests_monthly_actuals', 'test_lecture_attendance_source_no_db')]
    suites = [('feature', no_db + feature, 198, ROOT),
              ('current_learning_timing', no_db + ['learner_api.tests_subject_timing_no_db',
                  'learner_api.test_current_learning_no_db'], 49, ROOT),
              ('consumers', no_db, 148, ROOT),
              ('parallel', no_db + ['learner_api.tests_parallel_attendance',
                  'learner_api.tests_attendance_lectures',
                  'learner_api.test_lecture_reflection_time_no_db'], 130, ROOT)]
    for name, count in [('canonical_ksb_source', 38), ('required_attendance', 16),
            ('monthly_log_status', 20), ('monthly_actual_invalidation', 38),
            ('reflection_progress_link', 48), ('ksb45_window', 4)]:
        suites.append((name, [py, f'backend/scripts/test_{name}_postgres.py'], count, ROOT))
    suites.extend([
        ('teams_backend', [py, 'backend/scripts/test_notification_teams_postgres.py',
            '--report', 'backend/reports/historical-ksb-final-teams-details.json'], 125, ROOT),
        ('cache_verifier', [py, 'backend/scripts/test_ksb45_cache_verification.py'], 6, ROOT),
        ('source_window', [py, 'backend/scripts/test_ksb45_source_window.py'], 2, ROOT),
        ('teams_frontend', ['npm.cmd', '--prefix', 'frontend', 'run', 'test:teams'], 183, ROOT),
        ('dashboard', ['node', 'node_modules/vitest/vitest.mjs', 'run',
            'src/pages/learner/__tests__/pages.test.tsx',
            'src/pages/workspace/learner/__tests__/DashboardWeeklyTab.test.tsx',
            '--reporter=json', '--outputFile=../backend/reports/historical-ksb-final-dashboard.json'],
            116, ROOT / 'frontend'),
        ('typecheck', ['npm.cmd', 'run', 'type-check'], None, ROOT / 'frontend'),
        ('lint', ['node', 'node_modules/eslint/bin/eslint.js',
            'src/pages/learner/__tests__/pages.test.tsx', '--report-unused-disable-directives',
            '--max-warnings', '0'], None, ROOT / 'frontend'),
    ])
    with SourceWindow(source_paths() - {gate_path}):
        digest = application_digest()
        gate = {'result': 'RUNNING', 'application_sha256': digest, 'passed': 0,
                'started_at': datetime.now(timezone.utc).isoformat(), 'suites': [],
                'correction_execution': 'NOT_RUN'}
        (PACKAGE / 'regression-gate-before-final.json').write_bytes(gate_path.read_bytes())
        def save():
            for path in (gate_path, ROOT / 'backend/reports/historical-ksb-reconciled-regression-results.json'):
                path.write_text(json.dumps(gate, indent=2) + '\n')
        save()
        for name, command, expected, cwd in suites:
            print(f'Starting {name}', flush=True)
            relative = f'backend/reports/historical-ksb-final-{name}.log'
            with (ROOT / relative).open('w', encoding='utf-8') as log:
                result = subprocess.run(command, cwd=cwd, stdout=log, stderr=subprocess.STDOUT)
            output = (ROOT / relative).read_text(encoding='utf-8', errors='replace')
            try:
                require(result.returncode == 0, f'{name} failed; see {relative}')
                if name == 'dashboard':
                    data = json.loads((ROOT / 'backend/reports/historical-ksb-final-dashboard.json').read_text())
                    require(data['success'] and data['numTotalTests'] == data['numPassedTests'] == expected
                            and data['numFailedTests'] == data['numPendingTests'] == 0,
                            'Dashboard coverage/count gate failed')
                elif name == 'teams_frontend':
                    clean = re.sub(r'\x1b\[[0-9;]*m', '', output)
                    require(re.search(r'Tests\s+183 passed \(183\)', clean) is not None,
                            'Frontend Teams coverage/count gate failed')
                elif expected is not None:
                    counts = re.findall(r'Ran (\d+) tests?', output)
                    require(counts and int(counts[-1]) == expected and
                            re.search(r'^OK\s*$', output, re.M) is not None,
                            f'{name} count or no-skips gate failed')
                require(application_digest() == digest, 'Source changed during regression validation')
            except BaseException:
                gate.update(result='BLOCKED', failed_suite=name)
                save()
                raise
            gate['suites'].append({'suite': name, 'passed': expected or 0,
                'command': command, 'cwd': str(cwd), 'log': relative, 'result': 'PASS'})
            gate['passed'] += expected or 0
            save()
            print(f'Passed {name}: {expected if expected is not None else "check"}', flush=True)
        gate.update(result='PASS', completed_at=datetime.now(timezone.utc).isoformat(),
                    correction_execution='AWAITING_FRESH_WINDOW', frontend_typecheck='PASS')
        save()
        print(f'All regression gates passed: {gate["passed"]} tests', flush=True)
        run(execute=True)


if __name__ == '__main__':
    main()
