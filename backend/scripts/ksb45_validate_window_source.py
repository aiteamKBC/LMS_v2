"""Validate preserved concurrent Dashboard edits without repeating unchanged suites."""
import hashlib
import json
from pathlib import Path
import subprocess

from ksb45_dev_correction import ROOT, application_digest, require
from ksb45_isolated_execution import PACKAGE, source_paths
from ksb45_source_window import SourceWindow

CHANGED=[
    'frontend/src/pages/learner/__tests__/pages.test.tsx',
    'frontend/src/pages/workspace/learner/DashboardTabs.tsx',
    'frontend/src/pages/workspace/learner/__tests__/DashboardWeeklyTab.test.tsx',
    'frontend/src/pages/workspace/learner/page.tsx',
    'frontend/src/pages/workspace/learner/tabs/DashboardWeeklyTab.tsx',
]
VALIDATED_HEAD='40b7ba832bedb3a46f7e8670c71f951c00f897b2'


def main():
    gate_path=PACKAGE/'reconciled-regression-gate.json'
    with SourceWindow(source_paths()-{gate_path}):
        gate=json.loads(gate_path.read_text())
        scope=['backend/learner_api','backend/curriculum_api','backend/coach_api','backend/old_otjh',
               'backend/config','backend/audit_api','backend/manual_audit_api','frontend/src','frontend/package.json']
        known=hashlib.sha256(subprocess.check_output(['git','rev-parse',VALIDATED_HEAD],cwd=ROOT))
        known.update(subprocess.check_output(['git','diff','--binary',VALIDATED_HEAD,'--',*scope,
            *[':!'+p for p in CHANGED]],cwd=ROOT))
        paths=subprocess.check_output(['git','ls-files','--others','--exclude-standard','-z','--',*scope],cwd=ROOT).decode().split('\0')
        for name in sorted(p for p in paths if p.endswith(('.py','.ts','.tsx'))):
            known.update(name.encode())
            known.update(hashlib.sha256((ROOT/name).read_bytes()).digest())
        require(known.hexdigest()==gate['application_sha256'],'Changes extend beyond the five identified Dashboard files')
        current=application_digest()
        with (ROOT/'backend/reports/historical-ksb-dashboard-current-tests.log').open('w') as log:
            result=subprocess.run(['node','node_modules/vitest/vitest.mjs','run',
                'src/pages/learner/__tests__/pages.test.tsx',
                'src/pages/workspace/learner/__tests__/DashboardWeeklyTab.test.tsx',
                '--reporter=json','--outputFile=../backend/reports/historical-ksb-dashboard-current-tests.json'],
                cwd=ROOT/'frontend',stdout=log,stderr=subprocess.STDOUT)
        require(result.returncode==0,'Current Dashboard regression tests failed')
        tests=json.loads((ROOT/'backend/reports/historical-ksb-dashboard-current-tests.json').read_text())
        require(tests['success'] and tests['numTotalTests']==tests['numPassedTests'] and
                tests['numFailedTests']==tests['numPendingTests']==0,'Incomplete Dashboard regression results')
        with (ROOT/'backend/reports/historical-ksb-dashboard-current-typecheck.log').open('w') as log:
            result=subprocess.run(['npm.cmd','run','type-check'],cwd=ROOT/'frontend',stdout=log,stderr=subprocess.STDOUT)
        require(result.returncode==0,'Current frontend type check failed')
        require(application_digest()==current,'Source changed during validation')
        (PACKAGE/'regression-gate-before-dashboard.json').write_text(json.dumps(gate,indent=2))
        gate['suites'].append({'suite':'dashboard-current-source','passed':tests['numPassedTests'],
            'log':'backend/reports/historical-ksb-dashboard-current-tests.json'})
        gate.update(result='PASS',application_sha256=current,passed=sum(r['passed'] for r in gate['suites']),
            preserved_source_proof={'previous_digest':known.hexdigest(),'validated_head':VALIDATED_HEAD,
                'current_head':subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT).decode().strip(),
                'changed_files':CHANGED},
            frontend_typecheck='PASS',correction_execution='AWAITING_FRESH_WINDOW')
        for path in (gate_path,ROOT/'backend/reports/historical-ksb-reconciled-regression-results.json'):
            path.write_text(json.dumps(gate,indent=2)+'\n')
        print(json.dumps({'unchanged_tested_source_verified':True,'new_dashboard_tests':tests['numPassedTests'],
            'frontend_typecheck':'PASS','total_tests':gate['passed']}))


if __name__=='__main__':
    main()
