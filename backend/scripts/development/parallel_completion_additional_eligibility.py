"""SELECT-only canonical eligibility audit for additional population impacts."""
from collections import Counter
from datetime import datetime,timezone
import json
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/'.local/db04-e3-b-20261207'))
from inspect_source import connect
OUT=ROOT/'backend/.qa-tmp/parallel-completion-20270102/additional-impacted'

def main():
    evidence=json.loads((OUT/'development-evidence.private.json').read_text())
    mappings=json.loads((OUT/'canonical-mapping-validation.private.json').read_text())
    originals=[r for r in evidence['registers'] if r.get('parallel_source_occurrence_id')]
    ids=sorted({r['parallel_source_occurrence_id'] for r in originals})
    with connect('development') as db:
        occurrences={r['id']:r for r in db.execute('''SELECT o.id,o.status,o.attendance_report_id,o.scheduled_end,
            s.module_catalogue_id,s.status series_status FROM curriculum.live_session_occurrences o
            JOIN curriculum.live_sessions s ON s.id=o.live_session_id WHERE o.id=ANY(%s)''',[ids])}
        decisions=list(db.execute('''SELECT learner_id,source_id,status,is_deleted FROM "Coach".coach_attendance_adjustment
            WHERE learner_id=ANY(%s) AND source='microsoft-teams' ''',
            [sorted({r['learner_profile_id'] for r in originals})]))
    rows=[];reused=Counter((r['learner_profile_id'],r['parallel_source_occurrence_id']) for r in originals)
    for r in originals:
        guest_id=r['parallel_source_occurrence_id'];occ=occurrences.get(guest_id,{})
        guests=[x for x in evidence['guests'] if x['learner_profile_id']==r['learner_profile_id']
            and x['occurrence_id']==guest_id and x['module_catalogue_id']==r['parallel_source_module_id']]
        raw=[x for x in evidence['raw'] if x['learner_profile_id']==r['learner_profile_id']
            and x['occurrence_id']==guest_id and x['identity_matches']==1 and x['total_attendance_seconds']>180]
        saved=guests[0] if len(guests)==1 else None
        qualifies=(saved['attendance_status']=='present' and (saved['qr_attendance_id'] is not None or
            saved['teams_attendance_status']=='present' and bool(saved['attendance_report_id']))) if saved else bool(raw)
        sources={guest_id,guest_id+':'+r['parallel_source_module_id'],r['occurrence_id'],r['occurrence_id']+':'+r['module_catalogue_id']}
        end=occ.get('scheduled_end')
        if end is not None and end.tzinfo is None:end=end.replace(tzinfo=timezone.utc)
        checks=dict(canonical_mapping=any(x['enrolment_id']==r['enrolment_id'] and x['original']==r['occurrence_id']
                        and x['canonical_mapping_valid'] for x in mappings),
            eligible_saved_or_unique_raw=bool(qualifies) and len(guests)<=1,
            current_report=bool(occ.get('attendance_report_id')),
            correct_guest_module=occ.get('module_catalogue_id')==r['parallel_source_module_id'],
            active_ended_guest=bool(occ) and occ['status'] not in {'cancelled','canceled','deleted','failed','superseded'}
                and occ['series_status'] not in {'cancelled','canceled','deleted','failed','superseded'}
                and end is not None and end<datetime.now(timezone.utc),
            no_absence_or_deleted_override=not any(x['learner_id']==r['learner_profile_id'] and x['source_id'] in sources
                and (x['is_deleted'] or x['status']=='absent') for x in decisions),
            guest_not_reused=reused[r['learner_profile_id'],guest_id]==1)
        rows.append(dict(enrolment_id=r['enrolment_id'],original=r['occurrence_id'],guest=guest_id,checks=checks,
            evidence_basis='canonical saved guest' if saved else 'unique raw Teams email identity',
            attended_seconds=saved['attended_seconds'] if saved else max((x['total_attendance_seconds'] for x in raw),default=0),
            verdict='ELIGIBLE' if all(checks.values()) else 'UNRESOLVED'))
    result=dict(read_only=True,captured_at=datetime.now(timezone.utc).isoformat(),rows=rows)
    (OUT/'eligibility.private.json').write_text(json.dumps(result,default=str,indent=2))
    print(json.dumps(dict(links=len(rows),verdicts=dict(Counter(r['verdict'] for r in rows)))))

if __name__=='__main__':main()
