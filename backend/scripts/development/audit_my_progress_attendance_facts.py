"""Read-only attendance facts under each environment's actual projection rule."""
import argparse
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
    parser.add_argument('environment', choices=['production', 'development'])
    parser.add_argument('--owners', type=Path, required=True)
    args = parser.parse_args()
    private = (Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups').resolve()
    if not args.owners.resolve().is_relative_to(private):
        raise ValueError('Private owner manifest required')
    scope = json.loads(args.owners.read_text())
    uuids = [r['uuid'] for r in scope]
    if not 1 <= len(uuids) <= 100 or len(set(uuids)) != len(uuids):
        raise ValueError('Bounded owner scope required')
    revision = subprocess.check_output(['git', 'rev-parse', 'origin/main' if args.environment == 'production' else 'HEAD'], text=True).strip()
    db, gateway, external, peer = bootstrap(args.environment, revision, neon_only=True)
    try:
        from learner_api import attendance_otjh, canonical_learning
        owners = db.execute('SELECT id,uuid::text,enrolment_id,aptem_id FROM ONLY "Learner".learners WHERE uuid::text=ANY(%s)', [uuids]).fetchall()
        if len(owners) != len(uuids) or not set(uuids) <= peer:
            raise ValueError('Unmatched owner')
        facts = attendance_otjh.read_bulk(owners, canonical_learning.query)
        data = {r['uuid']: facts[r['id']] for r in owners}
        (args.owners.parent / (args.environment + '-attendance-facts.private.json')).write_text(json.dumps(data, default=str))
        print(json.dumps({'environment': args.environment, 'owners': len(data),
                          'lectures': sum(len(r['lectures']) for r in data.values()),
                          'nonread_statements_blocked': gateway.calls['blocked_nonread']}))
    finally:
        db.close()
        if external is not None:
            external.close()


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(json.dumps({'status': 'blocked', 'error': type(error).__name__, 'sqlstate': getattr(error, 'sqlstate', None)}))
        raise SystemExit(1)
