"""Read-only application replay; private evidence, no HTTP or deployed-code claim."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import traceback

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'docs/audits'))
from home_runtime_parity import bootstrap


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('environment', choices=['production', 'development'])
    parser.add_argument('--owners', type=Path, required=True)
    parser.add_argument('--label', choices=['before', 'after'], required=True)
    args = parser.parse_args()
    private = (Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups').resolve()
    if not args.owners.resolve().is_relative_to(private):
        raise ValueError('Restricted owner manifest required')
    requested = json.loads(args.owners.read_text())
    if not 1 <= len(requested) <= 30:
        raise ValueError('Bounded scope required')
    os.environ['CURRICULUM_BATCHED_READS'] = 'false'
    runtime_paths = [ROOT / 'backend/learner_api' / name for name in
                     ('attendance_otjh.py', 'live_session_progress.py', 'monthly_actuals.py',
                      'monthly_log_attendance.py', 'canonical_learning.py', 'signature_references.py')]
    runtime_hashes = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in runtime_paths}
    revision = subprocess.check_output(['git', 'rev-parse',
        'origin/main' if args.environment == 'production' else 'HEAD'], text=True).strip()
    db, gateway, external, peers = bootstrap(args.environment, revision)
    try:
        from learner_api import canonical_learning as canonical, my_learning, overview_week
        from learner_api import attendance_otjh, monthly_logs
        from learner_api.models import EnrolmentUser
        from learner_api.journal_sources import learner_journal_reads
        from django.core.cache import cache
        for item in requested:
            if item['uuid'] not in peers:
                raise ValueError('Unmatched owner')
            owner_row = db.execute('SELECT id,enrolment_id,learner_type FROM ONLY "Learner".learners WHERE uuid::text=%s',
                                   [item['uuid']]).fetchone()
            cache.clear()
            result = {'environment': args.environment, 'revision': revision, 'status': 'started',
                      'captured_at': datetime.now(timezone.utc).isoformat()}
            def source():
                return EnrolmentUser.all_learners.only(*my_learning.SOURCE_FIELDS).get(pk=owner_row['enrolment_id'])
            with learner_journal_reads():
                owner = canonical.require_profile(owner_row['enrolment_id'])
                result['facts'] = attendance_otjh.read_bulk([owner], canonical.query)[int(owner['id'])]
                result['records'] = canonical.entries_for(owner, lineage_only=True, monthly_summary=True)
                result['catalogue'] = my_learning.read_catalogue(source(), owner_row['learner_type'], owner)
                print(json.dumps({'surface': 'catalogue', 'environment': args.environment, 'status': 'captured'}), flush=True)
                result['home'] = overview_week.read_week(source(), now=datetime.now(timezone.utc),
                    home_kind=owner_row['learner_type'], home_summary=True)['homeProgress']
                result['monthly_rows'] = canonical.rows_for(owner, result['records'])
                if args.environment == 'development':
                    learner = {'id': owner_row['enrolment_id'], 'aptem_id': owner.get('aptem_id'),
                               'name': owner['name'], 'programme': owner.get('programme') or '',
                               '_profile': owner, '_canonical_profile': owner, '_view_as': True}
                    result['monthly_summary'] = monthly_logs.summary_data(learner, include_open=True)
                modules = {str(r.get('attendance_module_id') or r.get('module_ref'))
                           for r in result['records'] if r.get('attendance_occurrence_id')}
                cards = result['catalogue']['modules']
                selected = [c['id'] for c in cards if c['id'].removeprefix('current:') in modules]
                result['details'] = {mid: my_learning.read_module(source(), owner_row['learner_type'], owner, mid)
                                     for mid in selected}
                signatures = db.execute('SELECT * FROM "Learner".learner_monthly_signatures WHERE learner_id=%s ORDER BY id', [owner['id']]).fetchall()
                result['signature_digest'] = hashlib.sha256(json.dumps(signatures, default=str, sort_keys=True).encode()).hexdigest()
                result['status'] = 'projected'
            result['blocked_nonread'] = gateway.calls['blocked_nonread']
            if args.environment == 'development' and runtime_hashes != {
                    path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in runtime_paths}:
                raise RuntimeError('Calculation changed during replay')
            result['runtime_hashes'] = runtime_hashes if args.environment == 'development' else {'revision': revision}
            ref = hashlib.sha256(item['uuid'].encode()).hexdigest()[:12]
            path = args.owners.parent / f'{args.label}-{args.environment}-{ref}.private.json'
            path.write_text(json.dumps(result, default=str), encoding='utf-8')
            print(json.dumps({'status': result['status'], 'environment': args.environment,
                'catalogue_hours': result['catalogue']['otjh']['actual'],
                'home_hours': result['home']['otjh']['actual'], 'details': len(result['details']),
                'blocked_nonread': result['blocked_nonread']}), flush=True)
    finally:
        db.close()
        if external is not None:
            external.close()


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(json.dumps({'status': 'blocked', 'error': type(error).__name__,
            'frames': [{'file': Path(f.filename).name, 'line': f.lineno}
                       for f in traceback.extract_tb(error.__traceback__)[-6:]]}))
        raise SystemExit(1)
