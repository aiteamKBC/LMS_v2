"""Replay the actual Home assignment calculation behind a SELECT-only gateway.

Stops immediately after Home's aggregation. Attendance is excluded because it
does not enter assignment counts. This is a service slice, not HTTP/UI proof.
"""
import argparse
from datetime import datetime
import json
import inspect
import logging
import os
from pathlib import Path
import subprocess
import sys
import traceback

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'docs/audits'))
from home_runtime_parity import bootstrap


class Captured(Exception):
    pass


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('environment', choices=('production', 'development'))
    parser.add_argument('--folder', required=True, type=Path)
    parser.add_argument('--at', required=True)
    parser.add_argument('--enrolment', type=int)
    parser.add_argument('--label', default='')
    parser.add_argument('--shards', type=int, default=1)
    parser.add_argument('--shard', type=int, default=0)
    args = parser.parse_args()
    if not 0 <= args.shard < args.shards or any(not (c.isalnum() or c=='-') for c in args.label):
        raise RuntimeError('Invalid shard or evidence label')
    folder = args.folder.resolve()
    if not folder.is_relative_to((Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups').resolve()) or not folder.is_dir():
        raise RuntimeError('Restricted evidence folder required')
    instant = datetime.fromisoformat(args.at)
    if not instant.tzinfo:
        raise RuntimeError('Timezone required')
    revision = subprocess.check_output(['git', 'rev-parse', 'origin/main' if args.environment == 'production' else 'HEAD'], cwd=ROOT, text=True).strip()
    db, gateway, external, peer = bootstrap(args.environment, revision, neon_only=True)
    try:
        from django.core.cache import cache
        from django.utils import timezone
        from learner_api import overview_week, home_progress
        from learner_api.journal_sources import learner_journal_reads
        from learner_api.models import EnrolmentUser
        from learner_api import canonical_learning
        from django.db import connections
        timezone.now = lambda: instant
        # Only the assignment slice is certified; no attendance substitution is
        # passed back to application code or presented as a full Home response.
        home_progress.lecture_register = lambda *a, **kw: []
        original = home_progress.summarise_home
        captured = {}
        def capture(activities, native, progress, submissions, assigned, start, end, lectures, historical_hours=0):
            result = original(activities, native, progress, submissions, assigned, start, end, lectures, historical_hours)
            captured.update(summary=result['assignments'], period=result['period'],
                activities=[r for r in activities if str(r.get('type', '')).lower() == 'assignment'],
                native=[r for r in native if str(r.get('type', '')).lower() == 'assignment'],
                progress=[r for r in progress if str(r.get('componentType', '')).lower() == 'assignment'],
                submissions=[r for r in submissions if r.get('activity_type') == 'assignment'], assigned=assigned)
            raise Captured()
        home_progress.summarise_home = capture
        warnings = []
        class CaptureWarnings(logging.Handler):
            def emit(self, record):
                warnings.append({'logger': record.name, 'level': record.levelname})
        logging.disable(logging.NOTSET)
        logging.getLogger().handlers = [CaptureWarnings()]
        logging.getLogger().setLevel(logging.WARNING)
        owners = db.execute('SELECT id,enrolment_id,uuid::text,learner_type FROM ONLY "Learner".learners ORDER BY id').fetchall()
        owners = [r for r in owners if r['uuid'] in peer and (args.enrolment is None or r['enrolment_id'] == args.enrolment)]
        owners = [r for index, r in enumerate(owners) if index % args.shards == args.shard]
        results = {'environment': args.environment, 'as_of': instant.isoformat(), 'revision': revision,
            'qualification': 'Actual assignment aggregation; excludes attendance and later Home stages; not authenticated API/UI verification', 'learners': {}}
        path = folder / (args.environment + ('-example' if args.enrolment else '')
            + ('-'+args.label if args.label else '') + (f'-{args.shard}' if args.shards>1 else '') + '-projection.private.json')
        for index, owner in enumerate(owners):
            cache.clear(); captured.clear(); warnings.clear()
            db.execute('SAVEPOINT assignment_owner')
            try:
                if owner['learner_type'] not in ('commercial', 'apprenticeship') or owner['enrolment_id'] is None:
                    raise RuntimeError('Missing enrolment or learner type')
                with learner_journal_reads():
                    source = EnrolmentUser.all_learners.only(*overview_week.HOME_SOURCE_FIELDS).get(pk=owner['enrolment_id'])
                    # Execute the same assignment inputs without unrelated
                    # whole-programme hours/KSB/attendance projections.
                    profile = canonical_learning.require_profile(source.pk)
                    source._canonical_profile = profile
                    with connections['enrolment'].cursor() as cur:
                        cur.execute(overview_week.HOME_SUBJECTS_SQL, [source.pk])
                        subjects = cur.fetchall()
                        assigned = [(mid, title) for mid, title, current in subjects if current]
                        mids = [mid for mid, _ in assigned]
                        flags = {'builder_columns': True}
                        parameters = [mids]
                        if 'learner_owned' in inspect.signature(overview_week.component_sql).parameters:
                            flags['learner_owned'] = True
                            parameters.append(source.pk)
                        cur.execute(overview_week.component_sql("'[]'::jsonb", **flags), parameters)
                        native = overview_week.rows(cur)
                        dates = (overview_week.home_activity_dates(cur, mids, native)
                                 if hasattr(overview_week, 'home_activity_dates') else
                                 overview_week.read_builder_activity_dates(cur, mids,
                                     components=overview_week.builder_components(native)))
                        for row in native:
                            row.update(dates.get(str(row['id'])) or overview_week.activity_schedule(row['title'], section_title=row['section_title']))
                        cur.execute('''SELECT id,kind,component_ref,quiz_ref,component_title,component_type,
                            module_title,week_title,reported_time,claimed_seconds,verified_seconds,time_tracking_source,
                            expected_otjh,submitted_at,passed,component_link_source
                            FROM "Learner".learner_progress_entries
                            WHERE learner_id=%s AND component_link_source IN ('direct','quiz_ref')
                              AND deleted_at IS NULL AND kind<>'activity_event' ''', [profile['id']])
                        records = overview_week.rows(cur)
                    progress = (overview_week.direct_progress_from_canonical(records)
                                if hasattr(overview_week, 'direct_progress_from_canonical')
                                else overview_week._direct_progress_records(source.pk))
                    activities = list(overview_week.merged_activities([], native, progress, set(), {}))
                    _, end = overview_week.week_bounds(instant)
                    home_progress.read_home_progress(source, owner['learner_type'], activities, native,
                        progress, assigned, end, canonical_metrics={}, canonical_records=records)
                raise RuntimeError('Assignment capture was not reached')
            except Captured:
                results['learners'][owner['uuid']] = {**captured, 'status': 'warning' if warnings else 'projected', 'warnings': list(warnings)}
            except Exception as error:
                db.execute('ROLLBACK TO SAVEPOINT assignment_owner')
                results['learners'][owner['uuid']] = {'status': 'blocked', 'error': type(error).__name__,
                    'private_error': str(error), 'frames': [{'file': Path(f.filename).name, 'line': f.lineno} for f in traceback.extract_tb(error.__traceback__)[-5:]]}
            finally:
                db.execute('RELEASE SAVEPOINT assignment_owner')
            if (index + 1) % 10 == 0 or index + 1 == len(owners):
                path.write_text(json.dumps(results, default=str), encoding='utf-8')
                print(json.dumps({'environment': args.environment, 'processed': index + 1, 'total': len(owners),
                    'blocked': sum(r['status'] == 'blocked' for r in results['learners'].values())}), flush=True)
        if gateway.calls['blocked_nonread'] or gateway.network_blocks['count']:
            raise RuntimeError('Reader attempted forbidden I/O; evidence is not verified')
    finally:
        db.close()


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(json.dumps({'status': 'BLOCKED', 'error': type(error).__name__}), flush=True)
        raise SystemExit(1)
