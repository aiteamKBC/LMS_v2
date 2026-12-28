"""SELECT-only actual Home replay with exact hour-contribution evidence.

Private, bounded owner manifests only. No application rules are replaced.
The pinned reference is a local Git object, not deployed-code attestation.
"""
import argparse
from copy import deepcopy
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
    parser.add_argument('environment', choices=('production', 'development'))
    parser.add_argument('--owners', type=Path, required=True)
    args = parser.parse_args()
    private = (Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups').resolve()
    if not args.owners.resolve().is_relative_to(private):
        raise ValueError('Restricted private manifest required')
    requested = json.loads(args.owners.read_text())
    if not 1 <= len(requested) <= 20 or len({r['uuid'] for r in requested}) != len(requested):
        raise ValueError('Use a bounded unambiguous owner manifest')
    for row in requested:
        if hashlib.sha256(row['uuid'].encode()).hexdigest()[:12] != row['reference']:
            raise ValueError('Reference does not match canonical owner')
    folder = args.owners.parent / ('hour-causes-' + args.environment)
    folder.mkdir(exist_ok=True)
    revision = subprocess.check_output(['git', 'rev-parse',
        'origin/main' if args.environment == 'production' else 'HEAD'], cwd=ROOT, text=True).strip()
    db, gateway, external, peer = bootstrap(args.environment, revision)
    evidence = {}
    try:
        from learner_api import canonical_learning as canonical, home_progress, live_session_progress
        from learner_api import overview_week
        from learner_api.models import EnrolmentUser
        from learner_api.journal_sources import learner_journal_reads
        from django.core.cache import cache

        original_metrics = canonical.metrics_from_records
        original_entries = canonical.entries_for
        original_overlay = home_progress.apply_canonical_home_metrics
        original_supplement = live_session_progress.supplement_module_hours

        def metrics(records, targets, **kw):
            records = list(records)
            result = original_metrics(records, targets, **kw)
            main_records = canonical.main_programme_records(records) if args.environment == 'development' else records
            contributions = [{'record': deepcopy(r), 'seconds': canonical.recorded_seconds(r)}
                             for r in main_records if r.get('accepted') is True]
            calculated = round(sum(r['seconds'] for r in contributions) / 3600, 4)
            if abs(calculated - result['otjh']['completed_actual']) > 0.00011:
                raise ValueError('Contribution evidence does not reproduce actual metrics')
            evidence.setdefault('metrics', []).append({'otjh': deepcopy(result['otjh']),
                'contributions': contributions, 'all_records': deepcopy(records)})
            return result

        def entries(*a, **kw):
            result = original_entries(*a, **kw)
            evidence.setdefault('entries', []).append({'flags': kw, 'records': deepcopy(result)})
            return result

        def overlay(home, value):
            result = original_overlay(home, value)
            evidence.setdefault('canonical_overlay', []).append({'before': deepcopy(home['otjh']),
                'metrics': deepcopy((value or {}).get('otjh')), 'after': deepcopy(result['otjh'])})
            return result

        def supplement(modules, records, credits, *a, **kw):
            before = deepcopy(modules)
            result = original_supplement(modules, records, credits, *a, **kw)
            evidence.setdefault('supplements', []).append({'before': before, 'records': deepcopy(records),
                'credits': deepcopy(credits), 'after': deepcopy(result)})
            return result

        canonical.metrics_from_records = metrics
        canonical.entries_for = entries
        home_progress.apply_canonical_home_metrics = overlay
        live_session_progress.supplement_module_hours = supplement
        if args.environment == 'development':
            from learner_api import home_free_courses
            original_combined = home_free_courses.combined_seconds
            original_monthly = home_progress.apply_monthly_home_hours

            def combined(records, native):
                result = original_combined(records, native)
                evidence.setdefault('free_hours', []).append({'records': deepcopy(records),
                    'native': [{'course': k[0], 'component': k[1], 'seconds': v} for k, v in native.items()],
                    'combined_seconds': result})
                return result

            def monthly(home, *a, **kw):
                result = original_monthly(home, *a, **kw)
                evidence.setdefault('monthly_overlay', []).append({'before': deepcopy(home['otjh']),
                    'after': deepcopy(result['otjh'])})
                return result

            home_free_courses.combined_seconds = combined
            home_progress.apply_monthly_home_hours = monthly

        owners = {r['uuid']: r for r in db.execute(
            'SELECT id,uuid::text,enrolment_id,learner_type FROM ONLY "Learner".learners WHERE uuid::text=ANY(%s)',
            [[r['uuid'] for r in requested]])}
        if len(owners) != len(requested) or not set(owners) <= peer:
            raise ValueError('Unmatched canonical owner')
        passed = 0
        for index, item in enumerate(requested):
            owner = owners[item['uuid']]
            evidence.clear()
            cache.clear()
            output = {'reference': item['reference'], 'environment': args.environment,
                      'revision': revision, 'captured_at': datetime.now(timezone.utc).isoformat()}
            db.execute('SAVEPOINT hour_cause_owner')
            try:
                if args.environment == 'development':
                    evidence['free_subject_attempts'] = db.execute('''SELECT id::text,free_component_ref,
                        definition->'studyTime' study_time FROM "Learner".subject_activity_attempts
                        WHERE learner_id=%s AND free_component_ref IS NOT NULL
                        AND submitted_at IS NOT NULL AND definition ? 'studyTime' ''',[owner['id']]).fetchall()
                with learner_journal_reads():
                    source = EnrolmentUser.all_learners.only(*overview_week.HOME_SOURCE_FIELDS).get(pk=owner['enrolment_id'])
                    if owner['learner_type'] not in ('commercial', 'apprenticeship'):
                        raise ValueError('Unknown learner kind')
                    result = overview_week.read_week(source, now=datetime.now(timezone.utc),
                        home_kind=owner['learner_type'], home_summary=True)
                output.update(status='projected', home=result['homeProgress'], evidence=evidence)
                passed += 1
            except Exception as error:
                db.execute('ROLLBACK TO SAVEPOINT hour_cause_owner')
                output.update(status='blocked', error=type(error).__name__, frames=[
                    {'file': Path(f.filename).name, 'line': f.lineno}
                    for f in traceback.extract_tb(error.__traceback__)[-7:]])
            finally:
                db.execute('RELEASE SAVEPOINT hour_cause_owner')
            (folder / (item['reference'] + '.private.json')).write_text(json.dumps(output, default=str), encoding='utf-8')
            print(json.dumps({'environment': args.environment, 'processed': index + 1,
                'population': len(requested), 'projected': passed}), flush=True)
        print(json.dumps({'completed': len(requested), 'projected': passed, 'database_writes': False,
                          'nonread_statements_blocked': gateway.calls['blocked_nonread']}), flush=True)
        return 0 if passed == len(requested) else 1
    finally:
        db.close()
        if external is not None:
            external.close()


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as error:
        print(json.dumps({'status': 'blocked', 'error': type(error).__name__}))
        raise SystemExit(1)
