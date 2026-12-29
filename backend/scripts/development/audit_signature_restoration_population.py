"""All-owner current-calculation invariance with authentic restored signatures.

One verified READ ONLY Dev snapshot, real SQL, no application writes or external
services. Reports only aggregate counts; detailed evidence stays private.
"""
import argparse
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'docs/audits'))
from home_runtime_parity import bootstrap


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--folder', type=Path, required=True)
    args = parser.parse_args()
    folder = args.folder.resolve()
    if not folder.is_relative_to((Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups').resolve()):
        raise ValueError('Private output required')
    restored = json.loads((folder / 'restored.private.json').read_text())
    revision = subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip()
    db, gateway, external, peers = bootstrap('development', revision, neon_only=True)
    try:
        from learner_api import attendance_otjh as policy, canonical_learning as canonical
        paths = [ROOT / 'backend/learner_api' / name for name in (
            'attendance_otjh.py', 'live_session_progress.py', 'monthly_log_attendance.py',
            'monthly_actuals.py', 'canonical_learning.py', 'signature_references.py')]
        hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
        def restored_read(sql, params):
            table = '"Learner".learner_monthly_signatures'
            if table in sql:
                sql = ('WITH restored_signatures AS (SELECT * FROM ' + table + ' UNION ALL '
                    + 'SELECT * FROM jsonb_populate_recordset(NULL::' + table + ',%s::jsonb)) '
                    + sql.replace(table, 'restored_signatures'))
                params = [json.dumps(restored['signatures']), *params]
            return canonical.query(sql, params)
        owners = db.execute('SELECT id,enrolment_id,aptem_id FROM ONLY "Learner".learners ORDER BY id').fetchall()
        failures, compared = [], 0
        for offset in range(0, len(owners), 40):
            batch = owners[offset:offset + 40]
            before = policy.read_bulk(batch, canonical.query)
            after = policy.read_bulk(batch, restored_read)
            for owner in batch:
                a, b = before[owner['id']], after[owner['id']]
                records = {str(r['id']): r for lecture in a['lectures'] for r in lecture['records']}
                evidence = deepcopy(list(records.values()))
                first, second = policy.projection(evidence, a), policy.projection(evidence, b)
                same = (first == second and policy.aggregate_delta(a, []) == policy.aggregate_delta(b, [])
                        and policy.monthly_deltas(a, []) == policy.monthly_deltas(b, [])
                        and evidence == list(records.values()))
                if not same:
                    failures.append(owner['id'])
                compared += 1
            print(json.dumps({'compared': compared, 'failures': len(failures)}), flush=True)
        assert hashes == {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
        summary = dict(status='PASS' if not failures else 'FAIL', compared=compared,
            unchanged_after_restoration=compared-len(failures), failures=len(failures),
            shared_writes=False, blocked_nonread=gateway.calls['blocked_nonread'], runtime_hashes=hashes)
        (folder / 'restoration-population-summary.json').write_text(json.dumps(summary, indent=2))
        (folder / 'restoration-population-failures.private.json').write_text(json.dumps(failures))
        print(json.dumps(summary))
        return bool(failures)
    finally:
        db.close()


if __name__ == '__main__':
    raise SystemExit(main())
