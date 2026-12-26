"""Compare actual lecture-service results using the read-only audit gateway.

Private output only; no views, catch-up settlement, Graph, or application startup
hooks. Production uses the pinned main reference; development uses local code.
"""
import argparse
from datetime import datetime
import json
import logging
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
    parser.add_argument('--folder', required=True, type=Path)
    parser.add_argument('--at', required=True)
    parser.add_argument('--only-file', type=Path)
    parser.add_argument('--shards', type=int, default=1)
    parser.add_argument('--shard', type=int, default=0)
    parser.add_argument('--resume-file', type=Path)
    args = parser.parse_args()
    if not 0 <= args.shard < args.shards:
        raise RuntimeError('Invalid read shard')
    base = (Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups').resolve()
    folder = args.folder.resolve()
    if base not in folder.parents or not folder.is_dir():
        raise RuntimeError('An existing protected evidence folder is required')
    fixed = datetime.fromisoformat(args.at)
    if fixed.tzinfo is None:
        raise RuntimeError('Explicit timezone required')
    revision = subprocess.check_output(['git', 'rev-parse',
        'origin/main' if args.environment == 'production' else 'HEAD'], cwd=ROOT, text=True).strip()
    db, gateway, external, peer = bootstrap(args.environment, revision)
    try:
        from django.utils import timezone
        from django.core.cache import cache
        from learner_api.models import EnrolmentUser
        from learner_api import lecture_progress as service
        from learner_api.attendance_rules import attendance_outcome
        from learner_api.attendance_lectures import session_key, ATTENDANCE_SOURCE_FIELDS
        timezone.now = lambda: fixed
        warnings = []
        class Capture(logging.Handler):
            def emit(self, record):
                if record.levelno >= logging.WARNING:
                    warnings.append({'logger': record.name, 'level': record.levelname})
        logging.disable(logging.NOTSET)
        logging.getLogger().handlers = [Capture()]
        logging.getLogger().setLevel(logging.WARNING)
        captured = []
        projection = service.project_live_attendance
        def capture(*a, **kw):
            rows = projection(*a, **kw)
            captured.extend(rows)
            return rows
        service.project_live_attendance = capture
        owners = db.execute('SELECT id,enrolment_id,uuid::text uuid FROM ONLY "Learner".learners ORDER BY id').fetchall()
        owners = [r for r in owners if r['uuid'] in peer]
        owners = [r for index, r in enumerate(owners) if index % args.shards == args.shard]
        if args.only_file:
            selected = set(json.loads(args.only_file.read_text()))
            owners = [r for r in owners if r['uuid'] in selected]
        result = {'environment': args.environment, 'revision': revision,
                  'as_of': fixed.isoformat(), 'qualification': 'Production main reference and development local code; not deployed HTTP attestation', 'learners': {}}
        path = folder / (args.environment + (f'-{args.shard}' if args.shards > 1 else '') + '.private.json')
        previous = json.loads(args.resume_file.read_text())['learners'] if args.resume_file else {}
        for index, owner in enumerate(owners):
            if previous.get(owner['uuid'], {}).get('status') == 'verified':
                result['learners'][owner['uuid']] = previous[owner['uuid']]
                continue
            cache.clear()
            captured.clear()
            warnings.clear()
            db.execute('SAVEPOINT attendance_owner')
            try:
                source = EnrolmentUser.all_learners.only(*ATTENDANCE_SOURCE_FIELDS).get(pk=owner['enrolment_id'])
                summary = service.read_lecture_progress(source)
                facts = [{
                    'identity': str(session_key(r)) + '-' + r['session_date'].isoformat(),
                    'source': r.get('source'), 'source_id': str(r.get('session_id')),
                    'date': r['session_date'].isoformat(), 'module': r.get('module_catalogue_id'),
                    'module_title': r.get('module_title'), 'title': r.get('session_title'),
                    'status': r.get('attendance_status'), 'outcome': attendance_outcome(r, fixed),
                    'basis': r.get('attendance_basis'), 'seconds': r.get('attended_seconds'),
                } for r in captured]
                result['learners'][owner['uuid']] = {'summary': summary, 'facts': facts,
                    'warnings': list(warnings), 'status': 'warning' if warnings else 'verified'}
            except Exception as error:
                db.execute('ROLLBACK TO SAVEPOINT attendance_owner')
                result['learners'][owner['uuid']] = {'status': 'blocked', 'error': type(error).__name__,
                    'private_error': str(error),
                    'frames': [{'file': Path(f.filename).name, 'line': f.lineno} for f in traceback.extract_tb(error.__traceback__)[-4:]]}
            finally:
                db.execute('RELEASE SAVEPOINT attendance_owner')
            if (index + 1) % 20 == 0 or index + 1 == len(owners):
                path.write_text(json.dumps(result, default=str), encoding='utf-8')
                counts = {status: sum(r['status'] == status for r in result['learners'].values())
                          for status in ['verified', 'warning', 'blocked']}
                print(json.dumps({'environment': args.environment, 'shard': args.shard, 'processed': index + 1,
                                  'total': len(owners), 'results': counts}), flush=True)
        path.write_text(json.dumps(result, default=str), encoding='utf-8')
    finally:
        db.close()
        if external:
            external.close()


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(json.dumps({'status': 'FAILED', 'error': type(error).__name__}), flush=True)
        raise SystemExit(1)
