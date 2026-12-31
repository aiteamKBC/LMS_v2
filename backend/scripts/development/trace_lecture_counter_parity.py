"""Read-only stage evidence for the Home lecture counter, stored privately."""
import argparse
from datetime import datetime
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
    parser.add_argument('--folder', type=Path, required=True)
    parser.add_argument('--selection', type=Path, required=True)
    parser.add_argument('--at', required=True)
    args = parser.parse_args()
    folder = args.folder.resolve()
    private = (Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups').resolve()
    if private not in folder.parents or not folder.is_dir():
        raise RuntimeError('Existing protected evidence folder required')
    instant = datetime.fromisoformat(args.at)
    if instant.tzinfo is None:
        raise RuntimeError('Timezone required')
    revision = subprocess.check_output(['git', 'rev-parse',
        'origin/main' if args.environment == 'production' else 'HEAD'], cwd=ROOT, text=True).strip()
    db, gateway, external, _ = bootstrap(args.environment, revision)
    try:
        from django.core.cache import cache
        from django.utils import timezone
        from learner_api import lecture_progress as service
        from learner_api.models import EnrolmentUser
        from learner_api.attendance_lectures import ATTENDANCE_SOURCE_FIELDS
        timezone.now = lambda: instant
        selection = set(json.loads(args.selection.read_text()))
        owners = db.execute('SELECT uuid::text, enrolment_id FROM ONLY "Learner".learners').fetchall()
        owners = [row for row in owners if row['uuid'] in selection]
        if {row['uuid'] for row in owners} != selection:
            raise RuntimeError('Selected ownership coverage changed')
        stage = {}
        original = {name: getattr(service, name) for name in
                    ('lecture_register', 'read_assigned_modules', 'read_classifications',
                     'delivery_timeline', 'project_live_attendance', '_progress')}
        def wrap(name):
            def read(*a, **kw):
                if name == '_progress':
                    a = (list(a[0]),) + a[1:]
                    stage.setdefault('counted_rows', []).append(a[0])
                value = original[name](*a, **kw)
                if name != '_progress':
                    stage[name] = value
                return value
            return read
        for name in original:
            setattr(service, name, wrap(name))
        results = {}
        for index, owner in enumerate(owners):
            cache.clear()
            stage.clear()
            db.execute('SAVEPOINT counter_trace')
            try:
                learner = EnrolmentUser.all_learners.only(*ATTENDANCE_SOURCE_FIELDS).get(pk=owner['enrolment_id'])
                summary = service.read_lecture_progress(learner)
                results[owner['uuid']] = dict(summary=summary, stages=dict(stage))
            except Exception as error:
                db.execute('ROLLBACK TO SAVEPOINT counter_trace')
                results[owner['uuid']] = {'error': type(error).__name__}
            finally:
                db.execute('RELEASE SAVEPOINT counter_trace')
            if (index + 1) % 10 == 0 or index + 1 == len(owners):
                (folder / (args.environment + '-trace.private.json')).write_text(
                    json.dumps(results, default=str), encoding='utf-8')
                print(json.dumps({'environment': args.environment, 'completed': index + 1,
                                  'total': len(owners)}), flush=True)
    finally:
        db.close()
        if external:
            external.close()


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(json.dumps({'status': 'failed', 'error': type(error).__name__}), flush=True)
        raise SystemExit(1)
