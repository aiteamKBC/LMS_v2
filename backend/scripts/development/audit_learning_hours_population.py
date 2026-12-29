"""Read-only application-reader evidence for a privately enumerated population.

Requires the existing verified audit transport and a private source snapshot.
No migrations, application startup hooks, authentication writes or live HTTP.
Outputs contain personal data: use an access-restricted directory outside Git.
"""
import argparse
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import traceback

ROOT = Path(__file__).resolve().parents[3]
sys.dont_write_bytecode = True


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--folder', type=Path, required=True)
    parser.add_argument('--phase', choices=('before', 'after', 'production'), required=True)
    parser.add_argument('--shard', type=int, default=0)
    parser.add_argument('--shards', type=int, default=1)
    parser.add_argument('--case', action='append')
    parser.add_argument('--label', help='Separate evidence directory for diagnostic recaptures')
    parser.add_argument('--detail', action='append', help='Limit diagnostic Module Details reads to these card references')
    args = parser.parse_args()
    if args.label and not all(c.isalnum() or c == '-' for c in args.label):
        parser.error('Diagnostic labels may contain only letters, numbers and hyphens.')
    folder = args.folder.resolve()
    if folder == ROOT or ROOT in folder.parents:
        parser.error('Learner evidence must remain outside the repository.')
    manifest = json.loads((folder / 'manifest.private.json').read_text())
    manifest = [row for index, row in enumerate(manifest)
                if index % args.shards == args.shard and
                (not args.case or row['case'] in args.case)]
    sys.path.insert(0, str(ROOT / 'docs/audits'))
    from home_runtime_parity import bootstrap, GitPython

    if args.phase == 'before':
        class SnapshotPython(GitPython):
            def __init__(self):
                source = json.loads((folder / 'before-source.private.json').read_text())
                self.paths, self.sources = {}, {}
                for path, body in source.items():
                    path = path.replace('\\', '/')
                    relative = path[len('backend/'):]
                    package = relative.endswith('/__init__.py')
                    name = (relative[:-12] if package else relative[:-3]).replace('/', '.')
                    self.paths[name] = (path, package)
                    self.sources[name] = body
        sys.meta_path.insert(0, SnapshotPython())
    revision = subprocess.check_output(['git', 'rev-parse', 'origin/main'], cwd=ROOT, text=True).strip()
    os.environ['CURRICULUM_BATCHED_READS'] = 'false'
    db, gateway, external, _ = bootstrap(
        'production' if args.phase == 'production' else 'development', revision)
    # A population replay can leave the external attendance snapshot idle while
    # a large catalogue is read. Keep these audit-only read-only transactions
    # alive; this changes no persistent setting or write protection.
    for connection in (db, external):
        if connection is not None:
            connection.execute("SET LOCAL idle_in_transaction_session_timeout='0'")
    output = folder / (args.phase + ('-v4' if args.phase == 'production' else '-v2'))
    if args.label:
        output = folder / (args.phase + '-' + args.label)
    output.mkdir(exist_ok=True)
    from learner_api import canonical_learning as canonical, my_learning, overview_week
    from learner_api import monthly_logs, attendance_otjh, live_session_progress
    from learner_api import training_plan_dashboard
    # This service does not exist in the pinned Production architecture.
    # Never import a newer local file into the historical source replay.
    if args.phase != 'production':
        from learner_api import home_free_courses
    from learner_api.free_course_summary import read_free_course_summary
    from learner_api.journal_sources import learner_journal_reads
    from learner_api.models import EnrolmentUser, LearnerProfile
    from learner_api.recorded_attendance import saved_delivery_mode
    from django.core.cache import cache

    captured, phase = [], [None]
    original_supplement = live_session_progress.supplement_module_hours

    def trace(metrics, records, credits):
        records, credits = list(records), list(credits)
        result = original_supplement(metrics, records, credits)
        if phase[0] == 'catalogue':
            captured.append(deepcopy(dict(metrics_before_supplement=metrics,
                records=records, credits=credits, metrics_after_supplement=result)))
        return result
    live_session_progress.supplement_module_hours = trace

    def stage(result, label, fn):
        phase[0] = label
        print(json.dumps(dict(phase=args.phase, case=result['case'], stage=label)), flush=True)
        try:
            with db.transaction(force_rollback=True):
                result[label] = fn()
        except Exception as exc:
            result['errors'][label] = dict(type=type(exc).__name__, frames=[
                (Path(frame.filename).name, frame.lineno)
                for frame in traceback.extract_tb(exc.__traceback__)[-8:]])
        return result.get(label)

    def digest(value):
        return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()

    def owned(table, owner):
        from psycopg import sql
        schema, name = table
        columns = {r['column_name'] for r in db.execute('''SELECT column_name
            FROM information_schema.columns WHERE table_schema=%s AND table_name=%s''', table)}
        key = next((field for field in ('learner_profile_link_id', 'learner_profile_id', 'learner_id')
                    if field in columns), None)
        if not key:
            return []
        return db.execute(sql.SQL('SELECT * FROM {}.{} WHERE {}=%s').format(
            sql.Identifier(schema), sql.Identifier(name), sql.Identifier(key)), [owner['id']]).fetchall()

    try:
        for item in manifest:
            path = output / (item['case'] + '.private.json')
            if path.exists():
                continue
            result = dict(case=item['case'], phase=args.phase, errors={},
                          captured_at=datetime.now(timezone.utc).isoformat(), production_reference=revision)
            owner = db.execute('''SELECT id,uuid::text,enrolment_id,full_name,learner_type
                FROM ONLY "Learner".learners WHERE uuid::text=%s''', [item['uuid']]).fetchone()
            if owner is None:
                result['availability'] = 'DEV_ONLY_NO_PRODUCTION_IDENTITY'
            else:
                result['identity'] = owner
                cache.clear()
                captured.clear()
                if owner['enrolment_id'] is None:
                    result['availability'] = 'NO_ENROLMENT_LINK_NO_LEARNER_SCREEN_IDENTITY'
                else:
                    try:
                        with learner_journal_reads():
                            profile = canonical.require_profile(owner['enrolment_id'])
                            result['owner'] = profile
                            def source():
                                value = EnrolmentUser.all_learners.only(*my_learning.SOURCE_FIELDS).get(pk=owner['enrolment_id'])
                                value._canonical_profile = profile
                                return value
                            def training():
                                value = source()
                                if args.phase != 'production':
                                    from learner_api.learning_plan import install_canonical_training_plan_modules
                                    install_canonical_training_plan_modules(value, profile)
                                return training_plan_dashboard.read_dashboard(value)
                            stage(result, 'catalogue', lambda: my_learning.read_catalogue(source(), owner['learner_type'], profile))
                            result['card_calculation_inputs'] = deepcopy(captured)
                            if captured:
                                result['catalogue_programme_seconds_before_rounding'] = str(sum(
                                    (Decimal(str(part.get('actual_seconds') or 0))
                                     for record in (captured[0]['records'] if args.phase == 'production'
                                                    else canonical.main_programme_records(captured[0]['records']))
                                     if canonical.counts_as_actual(record)
                                     for part in canonical.allocations(record)), Decimal(0)))
                            stage(result, 'records', lambda: canonical.entries_for(profile, lineage_only=True, monthly_summary=True))
                            stage(result, 'facts', lambda: attendance_otjh.read_bulk([profile], canonical.query)[profile['id']])
                            stage(result, 'home', lambda: overview_week.read_week(source(), now=datetime.now(timezone.utc),
                                home_kind=owner['learner_type'], home_summary=True)['homeProgress'])
                            learner = dict(id=owner['enrolment_id'], aptem_id=profile.get('aptem_id'), name=profile['name'],
                                programme=profile.get('programme') or '', _profile=profile, _canonical_profile=profile, _view_as=True)
                            stage(result, 'monthly_summary', lambda: monthly_logs.summary_data(learner, include_open=True))
                            stage(result, 'monthly_rows', lambda: canonical.rows_for(profile, result['records']))
                            stage(result, 'training_plan', training)
                            if args.phase != 'production':
                                stage(result, 'free_course_hours', lambda: home_free_courses.actual_hours(profile, result.get('records')))
                            else:
                                result['free_course_hours_availability'] = 'NOT_EXPOSED_BY_PINNED_PRODUCTION_SERVICE'
                            if args.phase == 'production':
                                # Production's Home reader already invokes this
                                # service with its actual freeCourseCards and
                                # assignedModuleIds. Main-programme cards are
                                # not interchangeable with that scope.
                                stage(result, 'free_course_summary', lambda: result['home']['freeCourses'])
                                result['free_course_summary_provenance'] = 'ACTUAL_HOME_LEARNING_PROGRESS_READER'
                            else:
                                stage(result, 'free_course_summary', lambda: read_free_course_summary(LearnerProfile(id=profile['id'])))
                            stage(result, 'delivery_mode', lambda: saved_delivery_mode(owner['enrolment_id']))
                            result['details'] = {}
                            for card in result.get('catalogue', {}).get('modules', []):
                                ref = card['id']
                                if args.detail and ref not in args.detail:
                                    continue
                                if not ref.startswith(('current:', 'legacy:')):
                                    continue
                                value = stage(result, 'detail:' + ref, lambda ref=ref:
                                    my_learning.read_module(source(), owner['learner_type'], profile, ref))
                                if value is not None:
                                    result['details'][ref] = result.pop('detail:' + ref)
                    except Exception as exc:
                        result['errors']['identity_or_scope'] = dict(type=type(exc).__name__, frames=[
                            (Path(frame.filename).name, frame.lineno)
                            for frame in traceback.extract_tb(exc.__traceback__)[-8:]])
                for key, table in (
                    ('raw_progress', ('Learner', 'learner_progress_entries')),
                    ('signatures', ('Learner', 'learner_monthly_signatures')),
                    ('targets', ('Learner', 'learner_monthly_targets')),
                    ('manual_corrections', ('Coach', 'coach_attendance_adjustment')),
                    ('manual_attendance', ('Coach', 'coach_manual_attendance')),
                    ('register', ('curriculum', 'live_session_learner_attendance'))):
                    stage(result, key, lambda table=table: owned(table, owner))
                result['source_fingerprint'] = digest({k: sorted(result.get(k, []), key=lambda r: str(r.get('id')))
                    for k in ('raw_progress', 'signatures', 'targets', 'manual_corrections', 'manual_attendance', 'register')})
                result['signature_digest'] = digest(sorted(result.get('signatures', []), key=lambda r: str(r['id'])))
            result['read_only'] = db.execute("SELECT current_setting('transaction_read_only') ro").fetchone()['ro']
            result['blocked_nonread'] = gateway.calls['blocked_nonread']
            path.write_text(json.dumps(result, default=str), encoding='utf-8')
            print(json.dumps(dict(phase=args.phase, case=item['case'], complete=True, errors=len(result['errors']))), flush=True)
        (output / f'run-{args.shard}.json').write_text(json.dumps(dict(
            complete=True, cases=len(manifest), blocked_nonread=gateway.calls['blocked_nonread'])))
    finally:
        db.close()
        if external is not None:
            external.close()


if __name__ == '__main__':
    main()
