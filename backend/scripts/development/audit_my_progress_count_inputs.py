"""Read-only identity evidence behind Home counts; private files, no HTTP/auth claim."""
import argparse
from datetime import datetime, timezone
import hashlib
import inspect
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'docs/audits'))
from home_runtime_parity import bootstrap
from restore_production_plan_coverage import secure_folder


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('environment', choices=('production', 'development'))
    parser.add_argument('--owner-file', type=Path, required=True)
    parser.add_argument('--free-courses', action='store_true')
    parser.add_argument('--hours-evidence', action='store_true')
    args = parser.parse_args()
    if args.free_courses:
        # Use the application's equivalent individual-SELECT path: the strict
        # audit transport deliberately rejects multi-statement batches.
        os.environ['CURRICULUM_BATCHED_READS'] = 'false'
    private = (Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups').resolve()
    if not args.owner_file.resolve().is_relative_to(private):
        raise ValueError('Restricted owner inventory required')
    requested = {r['uuid'] for r in json.loads(args.owner_file.read_text())}
    if not 1 <= len(requested) <= 20:
        raise ValueError('Use a bounded owner sample')
    folder = secure_folder('my-progress-count-inputs-' + args.environment)
    revision = subprocess.check_output(['git', 'rev-parse',
        'origin/main' if args.environment == 'production' else 'HEAD'], cwd=ROOT, text=True).strip()
    db, gateway, external, peer = bootstrap(args.environment, revision)
    try:
        from learner_api import module_progress, overview_week, canonical_learning
        from learner_api.models import EnrolmentUser
        from learner_api.journal_sources import learner_journal_reads
        from django.core.cache import cache
        original = module_progress._module_progress_facts
        original_entries = canonical_learning.entries_for
        evidence = {}
        if args.hours_evidence:
            from learner_api import live_session_progress
            original_credits = live_session_progress.read_live_credits
            original_supplement = live_session_progress.supplement_module_hours

            def credits(*a, **kw):
                result = original_credits(*a, **kw)
                evidence.setdefault('live_credits', []).append(result)
                return result

            def supplement(modules, records, credits, *a, **kw):
                result = original_supplement(modules, records, credits, *a, **kw)
                evidence.setdefault('hour_supplements', []).append({
                    'modules': modules, 'records': records, 'credits': credits, 'result': result})
                return result

            live_session_progress.read_live_credits = credits
            live_session_progress.supplement_module_hours = supplement

        def capture(activity, detail, current, progress, titles=None):
            result = original(activity, detail, current, progress, titles)
            fields = ('componentId', 'moduleId', 'type', 'isQuiz', 'quizMeta',
                      'attendanceCompleted', 'liveSessionLearning')
            evidence['facts'] = {
                'modules': [{k: row[k] for k in ('id', 'total', 'completed')} for row in result['modules']],
                'native': [{k: row.get(k) for k in fields} for row in result['nativeComponents']],
                'detail': [{k: row.get(k) for k in fields} for row in detail['components']],
                'retained': [{k: row.get(k) for k in fields} for row in detail.get('retiredQuizComponents', [])],
                'progress': progress, 'quiz_attempts': detail['quizAttempts'],
                'historical': [{k: row.get(k) for k in ('activity_id', 'group_id', 'completed')}
                               for row in (activity or {}).get('activities', [])],
            }
            return result

        def entries(*a, **kw):
            result = original_entries(*a, **kw)
            fields = ('id', 'source_system', 'source_activity_id', 'source_attempt_key',
                      'kind', 'actual_seconds', 'actual_basis', 'accepted', 'reporting_month',
                      'component_ref', 'module_ref', 'free_course_ref', 'free_component_ref')
            evidence.setdefault('entries', []).append({'flags': kw,
                'records': [{k: row.get(k) for k in fields} for row in result]})
            return result

        module_progress._module_progress_facts = capture
        canonical_learning.entries_for = entries
        owners = db.execute('SELECT uuid::text,enrolment_id,learner_type FROM ONLY "Learner".learners WHERE uuid::text=ANY(%s)',
                            [sorted(requested)]).fetchall()
        if len(owners) != len(requested) or not requested <= peer:
            raise ValueError('Unmatched owner sample')
        for owner in owners:
            evidence.clear()
            cache.clear()
            with learner_journal_reads():
                source = EnrolmentUser.all_learners.only(*overview_week.HOME_SOURCE_FIELDS).get(pk=owner['enrolment_id'])
                if owner['learner_type'] not in ('apprenticeship', 'commercial'):
                    raise ValueError('Unverified learner kind')
                result = overview_week.read_week(source, now=datetime.now(timezone.utc),
                    home_kind=owner['learner_type'], home_summary=True)
            if args.free_courses:
                if args.environment != 'development':
                    raise ValueError('Separate Free Course contract is Dev-specific')
                from learner_api import free_courses_view
                free_owner, error = free_courses_view._resolve_source(owner['learner_type'], owner['enrolment_id'])
                if error is not None or free_courses_view._is_withdrawn(free_owner):
                    evidence['free_courses'] = {'status': 'identity_or_withdrawn_prerequisite'}
                else:
                    # Actual read-only service body; no authentication assertion.
                    response = inspect.unwrap(free_courses_view.free_courses)(
                        SimpleNamespace(method='GET'), owner['learner_type'], owner['enrolment_id'])
                    payload = json.loads(response.content)
                    if response.status_code != 200:
                        raise RuntimeError('Free Course projection failed')
                    courses = payload['freeCourses']
                    if len({r['freeCourseId'] for r in courses}) != len(courses):
                        raise ValueError('Duplicate Free Course projection')
                    if any(not 0 <= r['completedActivities'] <= r['activityCount'] for r in courses):
                        raise ValueError('Invalid Free Course counters')
                    evidence['free_courses'] = {
                        'modules': {'completed': sum(r['activityCount'] > 0 and r['completedActivities'] == r['activityCount'] for r in courses), 'total': len(courses)},
                        'activities': {'completed': sum(r['completedActivities'] for r in courses), 'total': sum(r['activityCount'] for r in courses)},
                        'course_ids': [r['freeCourseId'] for r in courses],
                    }
            ref = hashlib.sha256(owner['uuid'].encode()).hexdigest()[:12]
            (folder / (ref + '.private.json')).write_text(json.dumps({
                'reference': ref, 'environment': args.environment, 'revision': revision,
                'captured_at': datetime.now(timezone.utc).isoformat(),
                'home': result['homeProgress'], 'evidence': evidence}, default=str, indent=2), encoding='utf-8')
        print(json.dumps({'captured': len(owners), 'folder': folder.name, 'database_writes': False,
                          'nonread_statements_blocked': gateway.calls['blocked_nonread']}))
    finally:
        db.close()
        if external is not None:
            external.close()


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        import traceback
        print(json.dumps({'status': 'blocked', 'error': type(error).__name__,
                          'frames': [{'file': Path(frame.filename).name, 'line': frame.lineno}
                                     for frame in traceback.extract_tb(error.__traceback__)[-6:]]}))
        raise SystemExit(1)
