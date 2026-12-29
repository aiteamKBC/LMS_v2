"""Compare old/new attendance calculations on one verified read-only Dev snapshot."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import types

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'docs/audits'))
from home_runtime_parity import bootstrap


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--folder', type=Path, required=True)
    args = parser.parse_args()
    private = (Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups').resolve()
    if not args.folder.resolve().is_relative_to(private):
        raise ValueError('Restricted output folder required')
    revision = subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip()
    db, gateway, external, peers = bootstrap('development', revision, neon_only=True)
    try:
        from learner_api import attendance_otjh as current, canonical_learning as canonical
        current_hash = hashlib.sha256(Path(current.__file__).read_bytes()).hexdigest()
        baseline = types.ModuleType('learner_api._baseline_attendance_otjh')
        baseline.__package__ = 'learner_api'
        source = subprocess.check_output(['git', 'show', revision + ':backend/learner_api/attendance_otjh.py']).decode('utf-8-sig')
        exec(compile(source, '<baseline-attendance>', 'exec'), baseline.__dict__)
        owners = db.execute('SELECT id,uuid::text,enrolment_id,aptem_id FROM ONLY "Learner".learners ORDER BY id').fetchall()
        changes, compared = [], 0
        for offset in range(0, len(owners), 40):
            batch = owners[offset:offset + 40]
            old = baseline.read_bulk(batch, canonical.query)
            new = current.read_bulk(batch, canonical.query)
            for owner in batch:
                ident = int(owner['id'])
                before, after = baseline.aggregate_delta(old[ident], []), current.aggregate_delta(new[ident], [])
                if abs(before - after) > 0.00001:
                    changes.append({'uuid': owner['uuid'], 'before_delta': before, 'after_delta': after,
                                    'before': old[ident], 'after': new[ident]})
                compared += 1
            print(json.dumps({'compared': compared, 'changed': len(changes)}), flush=True)
        (args.folder / 'population-changes.private.json').write_text(json.dumps(changes, default=str), encoding='utf-8')
        if current_hash != hashlib.sha256(Path(current.__file__).read_bytes()).hexdigest():
            raise RuntimeError('Calculation changed during population comparison')
        summary = {'compared': compared, 'changed': len(changes), 'unchanged': compared - len(changes),
                   'baseline_revision': revision, 'baseline_sha256': hashlib.sha256(source.encode()).hexdigest(),
                   'current_sha256': current_hash,
                   'database_writes': False, 'blocked_nonread': gateway.calls['blocked_nonread']}
        (args.folder / 'population-summary.json').write_text(json.dumps(summary), encoding='utf-8')
        print(json.dumps(summary))
    finally:
        db.close()


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(json.dumps({'status': 'blocked', 'error': type(error).__name__}))
        raise SystemExit(1)
