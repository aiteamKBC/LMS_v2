"""Reverify saved canonical eligibility, without reconstructing raw identity."""
import json
from datetime import datetime, timezone
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/'.local/db04-e3-b-20261207'))
from inspect_source import connect
OUT=ROOT/'backend/.qa-tmp/parallel-completion-20270102'
GUEST='OCC-A46E875D6D8247FF9D3C5F972E454ABD'

def main():
    with connect('development') as db:
        rows=db.execute('''SELECT r.*,l.enrolment_id,o.status occurrence_status,
            o.attendance_report_id current_report,s.status series_status
            FROM curriculum.live_session_learner_attendance r
            JOIN "Learner".learners l ON l.id=r.learner_profile_id
            JOIN curriculum.live_session_occurrences o ON o.id=r.occurrence_id
            JOIN curriculum.live_sessions s ON s.id=o.live_session_id
            WHERE l.enrolment_id=446 AND (r.occurrence_id=%s OR r.parallel_source_occurrence_id=%s)''',[GUEST,GUEST]).fetchall()
        guest=next(r for r in rows if r['occurrence_id']==GUEST)
        original=next(r for r in rows if r.get('parallel_source_occurrence_id')==GUEST)
        decisions=db.execute('''SELECT source_id,status,is_deleted FROM "Coach".coach_attendance_adjustment
            WHERE learner_id=%s AND source='microsoft-teams' AND source_id=ANY(%s)''',
            [guest['learner_profile_id'],[GUEST,GUEST+':'+guest['module_catalogue_id'],
             original['occurrence_id'],original['occurrence_id']+':'+original['module_catalogue_id']]]).fetchall()
        mapping=json.loads((OUT/'canonical-mapping-validation.private.json').read_text())
        checks=dict(unique_saved_guest=len([r for r in rows if r['occurrence_id']==GUEST])==1,
            saved_profile_identity=guest['learner_profile_id']==original['learner_profile_id'],
            saved_present=guest['attendance_status']=='present',
            saved_teams_verified=guest['teams_attendance_status']=='present',
            duration_above_threshold=guest['attended_seconds']>180,
            current_report_matches=bool(guest['attendance_report_id']) and guest['attendance_report_id']==guest['current_report'],
            active_guest=str(guest['occurrence_status']).lower() not in {'cancelled','canceled','deleted','failed','superseded'},
            no_absence_override=not any(r['is_deleted'] or r['status']=='absent' for r in decisions),
            canonical_equivalent_assigned_original=any(r['guest']==GUEST and r['original']==original['occurrence_id'] and r['canonical_mapping_valid'] for r in mapping),
            saved_parallel=original['attendance_basis']=='parallel' and original['attendance_status']=='present',
            same_guest_module=original['parallel_source_module_id']==guest['module_catalogue_id'])
        result=dict(captured_at=datetime.now(timezone.utc).isoformat(),read_only=True,checks=checks,
            attended_seconds=guest['attended_seconds'],registers=rows,overrides=decisions,
            verdict='ELIGIBLE_SAVED_CANONICAL_REGISTER' if all(checks.values()) else 'UNRESOLVED',
            raw_identity_verdict='Not independently reconstructed; no new identity link inferred',
            rule='parallel_attendance_register.reconcile_parallel_attendance: saved guest decision wins; present with QR or present Teams status and report is eligible')
        (OUT/'roobin-final-eligibility.private.json').write_text(json.dumps(result,default=str,indent=2))
        print(json.dumps({k:result[k] for k in ('verdict','checks','attended_seconds')}))

if __name__=='__main__': main()
