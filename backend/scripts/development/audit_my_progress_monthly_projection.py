"""SELECT-only comparison of saved Monthly Logs totals and a fresh projection."""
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
    parser.add_argument('--owners', type=Path, required=True)
    args = parser.parse_args()
    private = Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups'
    if not args.owners.resolve().is_relative_to(private.resolve()):
        raise ValueError('Private owner scope required')
    scope = json.loads(args.owners.read_text())
    if not 1 <= len(scope) <= 20:
        raise ValueError('Bounded scope required')
    revision = subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip()
    db, gateway, external, peer = bootstrap('development', revision)
    try:
        from learner_api import monthly_actuals, canonical_learning, monthly_log_attendance, attendance_otjh
        from learner_api.journal_sources import learner_journal_reads
        from django.utils import timezone
        rows = db.execute('''SELECT id,uuid::text,enrolment_id,aptem_id,programme_id,learner_type
            FROM ONLY "Learner".learners WHERE uuid::text=ANY(%s)''', [[o['uuid'] for o in scope]]).fetchall()
        owners = {r['uuid']: r for r in rows}
        if len(owners) != len(scope) or not set(owners) <= peer:
            raise ValueError('Owner scope mismatch')
        reports = []
        for item in scope:
            owner = owners[item['uuid']]
            with learner_journal_reads():
                saved = monthly_actuals.monthly_snapshot(owner)
                targets = {r['report_month']: float(r['target_hours'])
                           for r in monthly_actuals.selected_targets(owner) if r['target_hours'] is not None}
                states, totals, complete, records, unallocated = monthly_actuals.project(owner, targets, journal=True)
                displayed = canonical_learning.rows_for(owner, records)
                extra = attendance_otjh.additional_rows(displayed, monthly_log_attendance.read_rows(owner, now=timezone.now()))
                base = canonical_learning.metrics_from_records(records, targets)['otjh']['completed_actual']
            reports.append({'reference': item['reference'], 'saved': saved, 'fresh_totals': totals,
                            'fresh_complete': complete, 'canonical_hours': base,
                            'additional_attendance': extra, 'records': records})
            print(json.dumps({'processed': len(reports), 'saved_hours': saved['training_plan_totals']['accepted_hours'] if saved else None,
                              'fresh_hours': totals['accepted_hours'], 'canonical_hours': base,
                              'attendance_hours': sum(r['actual_hours'] for r in extra)}), flush=True)
        (args.owners.parent / 'monthly-projection-review.private.json').write_text(json.dumps(reports, default=str))
        print(json.dumps({'owners': len(reports), 'database_writes': False,
                          'nonread_statements_blocked': gateway.calls['blocked_nonread']}))
    finally:
        db.close()
        if external is not None:
            external.close()


if __name__ == '__main__':
    main()
