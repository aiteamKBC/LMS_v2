"""Read actual review-card projections with private output and denied writes/network."""
import argparse
from datetime import datetime
import json
import logging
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
    parser.add_argument('--folder', required=True, type=Path)
    parser.add_argument('--at', required=True)
    parser.add_argument('--profile', type=int)
    parser.add_argument('--only-file',type=Path)
    parser.add_argument('--shards', type=int, default=1)
    parser.add_argument('--shard', type=int, default=0)
    args = parser.parse_args()
    if not 0 <= args.shard < args.shards:
        raise RuntimeError('Invalid shard')
    folder = args.folder.resolve()
    base = (Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups').resolve()
    if base not in folder.parents or not folder.is_dir():
        raise RuntimeError('Protected private evidence folder required')
    fixed = datetime.fromisoformat(args.at)
    if fixed.tzinfo is None:
        raise RuntimeError('Explicit timezone required')
    revision = subprocess.check_output(['git', 'rev-parse', 'origin/main' if args.environment == 'production' else 'HEAD'], cwd=ROOT, text=True).strip()
    db, gateway, external, shared = bootstrap(args.environment, revision, neon_only=True)
    try:
        from django.utils import timezone
        from django.core.cache import cache
        from learner_api.models import EnrolmentUser, LearnerProfile
        from learner_api.training_plan_dashboard import plan_reviews
        from learner_api.dashboard_overview import reviews_to_date
        timezone.now = lambda: fixed
        warnings = []
        class Capture(logging.Handler):
            def emit(self, record):
                if record.levelno >= logging.WARNING:
                    warnings.append({'logger': record.name, 'level': record.levelname})
        logging.disable(logging.NOTSET)
        logging.getLogger().handlers = [Capture()]
        logging.getLogger().setLevel(logging.WARNING)
        fields = {}
        from psycopg import sql
        for model in (EnrolmentUser, LearnerProfile):
            table = sql.Identifier(*model._meta.db_table.strip('"').split('"."'))
            columns = {r.name for r in db.execute(sql.SQL('SELECT * FROM {} LIMIT 0').format(table)).description}
            fields[model] = [f.name for f in model._meta.concrete_fields if f.column in columns]
        owners = db.execute('SELECT id,enrolment_id,uuid::text uuid FROM ONLY "Learner".learners ORDER BY id').fetchall()
        owners = [r for r in owners if r['uuid'] in shared and (args.profile is None or r['id'] == args.profile)]
        owners = [r for index, r in enumerate(owners) if index % args.shards == args.shard]
        if args.only_file:
            selected=set(json.loads(args.only_file.read_text()))
            owners=[r for r in owners if r['uuid'] in selected]
        result = {'environment': args.environment, 'revision': revision, 'as_of': fixed.isoformat(),
                  'qualification': 'Database-backed production main reference versus local development code; not deployed HTTP attestation', 'learners': {}}
        path = folder / (args.environment + (f'-{args.shard}' if args.shards > 1 else '') + '-reviews.private.json')
        for i, owner in enumerate(owners):
            cache.clear()
            warnings.clear()
            db.execute('SAVEPOINT review_owner')
            try:
                if owner['enrolment_id'] is None:
                    result['learners'][owner['uuid']] = {'status': 'no_enrolment'}
                    continue
                source = EnrolmentUser.all_learners.only(*fields[EnrolmentUser]).get(pk=owner['enrolment_id'])
                profile = LearnerProfile.objects.only(*fields[LearnerProfile]).get(pk=owner['id'])
                events = plan_reviews(source, profile, ('mcr', 'progress-review', 'student-support'), dates_only=True)
                facts = [{k: r.get(k) for k in ('eventKey', 'source', 'sequence', 'status', 'date', 'targetDate', 'scheduledDate', 'reviewTemplateId', 'reviewInstanceId')} for r in events]
                result['learners'][owner['uuid']] = {'status': 'warning' if warnings else 'verified',
                    'summary': reviews_to_date(events, timezone.localdate(fixed).isoformat()),
                    'facts': facts, 'warnings': list(warnings), 'profile_id': owner['id']}
            except Exception as error:
                db.execute('ROLLBACK TO SAVEPOINT review_owner')
                result['learners'][owner['uuid']] = {'status': 'blocked', 'error': type(error).__name__, 'private_error': str(error)}
            finally:
                db.execute('RELEASE SAVEPOINT review_owner')
            if (i + 1) % 25 == 0 or i + 1 == len(owners):
                path.write_text(json.dumps(result, default=str), encoding='utf-8')
                print(json.dumps({'environment': args.environment, 'processed': i + 1, 'total': len(owners)}), flush=True)
        path.write_text(json.dumps(result, default=str), encoding='utf-8')
    finally:
        db.close()


if __name__ == '__main__':
    main()
