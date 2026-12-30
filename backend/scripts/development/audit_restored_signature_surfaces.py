"""Replay actual service readers using locally restored rows and READ ONLY Dev.

The restoration itself runs in disposable PostgreSQL first. This second stage
uses its resulting signatures/targets as SQL CTEs; shared tables never change.
No authentication/browser/deployed-code claim is made by this service replay.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys

import audit_attendance_hour_surfaces as audit


def verify(folder, expected_hours):
    if expected_hours is None:
        raise ValueError('Supply the independently established expected hours')
    source = json.loads((folder / 'source.private.json').read_text())
    target_ref = hashlib.sha256(source['development']['owner']['uuid'].encode()).hexdigest()[:12]
    owners = json.loads((folder / 'owners.private.json').read_text())
    paths = [audit.ROOT / 'backend/learner_api' / name for name in (
        'attendance_otjh.py', 'live_session_progress.py', 'monthly_actuals.py',
        'monthly_log_attendance.py', 'canonical_learning.py', 'signature_references.py')]
    hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
    for owner in owners:
        ref = hashlib.sha256(owner['uuid'].encode()).hexdigest()[:12]
        name = f'after-development-{ref}.private.json'
        before, after = [json.loads((folder / mode / name).read_text())
                         for mode in ('current-surfaces', 'restored-surfaces')]
        for result in (before, after):
            assert result['status'] == 'projected' and result['blocked_nonread'] == 0
            assert result['runtime_hashes'] == hashes, 'Calculation changed since capture'
        assert before['catalogue'] == after['catalogue'], 'Catalogue changed on restoration'
        assert before['records'] == after['records'], 'Canonical records changed on restoration'
        assert before['home']['otjh'] == after['home']['otjh'], 'Home changed on restoration'
        assert before['monthly_summary']['training_plan_totals'] == after['monthly_summary']['training_plan_totals']
        assert before['details'].keys() == after['details'].keys()
        assert all(before['details'][key]['detail'] == after['details'][key]['detail'] for key in before['details'])
        if ref == target_ref:
            assert after['catalogue']['otjh']['actual'] == expected_hours
            assert after['home']['otjh']['actual'] == expected_hours
            assert after['monthly_summary']['training_plan_totals']['accepted_hours'] == expected_hours
            assert after['details'], 'Affected Module Details was not checked'
    population = json.loads((folder / 'restoration-population-summary.json').read_text())
    assert population['status'] == 'PASS' and population['failures'] == 0
    assert population['runtime_hashes'] == hashes
    isolated = json.loads((folder / 'isolated-summary.json').read_text())
    assert isolated['status'] == 'PASS' and isolated['signature_integrity'] and isolated['signed_scopes_protected']
    result = dict(status='PASS', service_cases=len(owners), population=population['compared'],
        target_hours=expected_hours, four_service_surfaces=True, isolated_restoration=True,
        authenticated_browser=False, shared_writes=False)
    (folder / 'acceptance-summary.json').write_text(json.dumps(result, indent=2))
    print(json.dumps(result))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--folder', type=Path, required=True)
    parser.add_argument('--restored', action='store_true')
    parser.add_argument('--baseline', action='store_true', help='Load pre-change HEAD Python in memory')
    parser.add_argument('--verify', action='store_true')
    parser.add_argument('--expected-hours', type=float)
    args = parser.parse_args()
    folder = args.folder.resolve()
    if not folder.is_relative_to((Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups').resolve()):
        raise ValueError('Restricted evidence directory required')
    if args.verify:
        return verify(folder, args.expected_hours)
    state = json.loads((folder / 'restored.private.json').read_text()) if args.restored else None
    if args.baseline and args.restored:
        raise ValueError('Baseline and restored modes are separate comparisons')
    output = folder / ('baseline-surfaces' if args.baseline else 'restored-surfaces' if args.restored else 'current-surfaces')
    output.mkdir(exist_ok=True)
    owners = output / 'owners.private.json'
    owners.write_text((folder / 'owners.private.json').read_text())
    original = audit.bootstrap
    def bootstrap(*a, **kw):
        if args.baseline:
            from home_runtime_parity import GitPython
            sys.meta_path.insert(0, GitPython(a[1]))
        db, gateway, external, peers = original(*a, **kw)
        execute = gateway.execute
        if state:
            def overlay(sql, params=None):
                ctes, values = [], []
                for name, key in [('learner_monthly_signatures', 'signatures'), ('learner_monthly_targets', 'targets')]:
                    table = '"Learner".' + name
                    if table not in sql:
                        continue
                    alias = 'restored_' + name
                    sql = sql.replace(table, alias)
                    ids = [r['id'] for r in state[key]]
                    ctes.append(f'{alias} AS (SELECT * FROM {table} WHERE NOT (id=ANY(%s)) '
                        f'UNION ALL SELECT * FROM jsonb_populate_recordset(NULL::{table},%s::jsonb))')
                    values.extend([ids, json.dumps(state[key])])
                if ctes:
                    head = re.match(r'\s*WITH\s+(RECURSIVE\s+)?', sql, re.I)
                    sql = ((head.group(0) + ','.join(ctes) + ',' + sql[head.end():]) if head else
                           'WITH ' + ','.join(ctes) + ' ' + sql)
                    params = [*values, *(params or [])]
                return execute(sql, params)
            gateway.execute = overlay
        return db, gateway, external, peers
    audit.bootstrap = bootstrap
    sys.argv = ['audit', 'development', '--label', 'after', '--owners', str(owners)]
    audit.main()
    if args.baseline:
        for path in output.glob('after-development-*.private.json'):
            result = json.loads(path.read_text())
            result['runtime_hashes'] = {'revision': result['revision']}
            path.write_text(json.dumps(result))


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        import traceback
        print(json.dumps({'status': 'FAIL', 'error': type(error).__name__,
            'frames': [(Path(f.filename).name, f.lineno) for f in traceback.extract_tb(error.__traceback__)[-5:]]}))
        raise SystemExit(1)
