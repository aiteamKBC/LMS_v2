"""Reverse only an unchanged, privately receipted local hour-reference batch.

Append new audit revisions; retain original receipts, signatures and documents.
No source database writes or unrelated record restoration.
"""
import argparse
import json
import os
from pathlib import Path
from restore_my_progress_retired_evidence import connect, dev_writer, fetch, verify, preservation, items, GROUPS, HOUR_FIELDS
from restore_merged_journal_graph import update
from restore_production_plan_coverage import secure_folder


def main():
    ap=argparse.ArgumentParser();ap.add_argument('--receipt-folder',type=Path,required=True)
    modes=ap.add_mutually_exclusive_group();modes.add_argument('--apply',action='store_true');modes.add_argument('--rehearse',action='store_true')
    args=ap.parse_args();folder=args.receipt_folder.resolve()
    if not folder.is_relative_to((Path(os.environ['LOCALAPPDATA'])/'LMSPrivateBackups').resolve()):raise ValueError('Private receipt required')
    receipt=json.loads((folder/'receipt.json').read_text());data=json.loads((folder/'preimages.private.json').read_text())
    if not receipt.get('applied') or not receipt.get('independently_verified') or not 1<=len(data)<=10:raise ValueError('Verified bounded commit required')
    original={r['development']['progress']['id']:r['development'] for r in data}
    expected={int(k):v for k,v in json.loads((folder/'validated.private.json').read_text())['after'].items()}
    if original.keys()!=expected.keys() or len({r['uuid'] for r in original.values()})!=1:raise ValueError('Exact single-owner scope required')
    for pid,row in original.items():
        for group in GROUPS:
            for a,b in zip(items(row,group),items(expected[pid],group)):
                allowed=HOUR_FIELDS[group]|{'ssot_updated_at','last_seen_at','source_updated_at','updated_at'}
                if a['id']!=b['id'] or any(a.get(k)!=v for k,v in b.items() if k not in allowed):raise ValueError('Receipt includes non-hour change')
    db=dev_writer() if args.apply or args.rehearse else connect('development')
    try:
        ids=sorted(original);owners=sorted({r['progress']['learner_id'] for r in original.values()})
        if args.apply or args.rehearse:
            db.execute('SELECT id FROM ONLY "Learner".learners WHERE id=ANY(%s) FOR UPDATE',[owners]).fetchall()
            for group,(table,_) in GROUPS.items():
                row_ids=[r['id'] for graph in original.values() for r in items(graph,group)]
                if row_ids:db.execute('SELECT id FROM "Learner".'+table+' WHERE id=ANY(%s) ORDER BY id FOR UPDATE',[row_ids]).fetchall()
        current=fetch(db,ids);verify(current,expected)
        if not (args.apply or args.rehearse):print(json.dumps({'verified_records':len(ids)}));return
        protection=preservation(db,current);out=secure_folder('my-progress-reference-reversal')
        (out/'before.private.json').write_text(json.dumps(current,default=str))
        db.execute("SELECT set_config('lms.activity_revision_actor',%s,true)",[out.name])
        for group in ('journal','sources','progress'):
            live=fetch(db,ids)
            for pid in ids:
                for actual,want in zip(items(live[pid],group),items(original[pid],group)):
                    values={k:v for k,v in want.items() if actual.get(k)!=v and k not in {'ssot_updated_at','last_seen_at','source_updated_at','updated_at'}}
                    if not set(values)<=HOUR_FIELDS[group]|{'source_payload','source_course_ref','reporting_month'}:raise ValueError('Unexpected trigger change')
                    if values:update(db,GROUPS[group][0],actual,values)
        after=fetch(db,ids);verify(after,original)
        if preservation(db,after)!=protection:raise ValueError('Unrelated history changed')
        audited={r['progress_id'] for r in db.execute('SELECT DISTINCT progress_id FROM "Learner".learner_activity_revisions WHERE actor=%s',[out.name])}
        if audited!=set(ids):raise ValueError('Incomplete reversal audit')
        (out/'after.private.json').write_text(json.dumps(after,default=str))
        db.commit() if args.apply else db.rollback()
    except BaseException:
        db.rollback();raise
    finally:db.close()
    fresh=connect('development')
    try:
        if fetch(fresh,ids)!=(after if args.apply else current) or preservation(fresh,after)!=protection:raise ValueError('Independent verification failed')
    finally:fresh.close()
    result={'records':len(ids),'applied':args.apply,'rollback_rehearsal':args.rehearse,'independently_verified':True,'reversed_receipt':folder.name,'folder':str(out)}
    (out/'receipt.json').write_text(json.dumps(result));print(json.dumps(result))


if __name__=='__main__':
    try:main()
    except Exception as e:
        print(json.dumps({'status':'blocked','error':type(e).__name__,'guard':str(e) if isinstance(e,ValueError) else None}));raise SystemExit(1)
