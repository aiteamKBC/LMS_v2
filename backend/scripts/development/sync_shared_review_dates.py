"""Restore source review-date metadata, without touching hours or notifications."""
import argparse
import json
from pathlib import Path
from psycopg.types.json import Jsonb
import sync_shared_learner_attendance as core

KEYS=('current','verified','date_semantics','planned_at')


def rows(db,ids):
    return {r['id']:r for r in db.execute('''SELECT id,learner_id,aptem_review_id,
        review_data->'aptem_modern' modern FROM "Learner".reviews WHERE id=ANY(%s)''',[ids])}


def untouched(db):
    stripped='to_jsonb(r)'+''.join(" #- '{review_data,aptem_modern,"+key+"}'" for key in KEYS)
    return db.execute("SELECT count(*) n,md5(coalesce(string_agg(h,',' ORDER BY h),'')) hash FROM (SELECT md5(("+stripped+")::text) h FROM \"Learner\".reviews r) x").fetchone()


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--differences',type=Path,required=True)
    modes=parser.add_mutually_exclusive_group()
    modes.add_argument('--rehearse',action='store_true')
    modes.add_argument('--apply',action='store_true')
    args=parser.parse_args()
    ops=json.loads(args.differences.read_text())
    p,d=core.connect('production'),core.connect('development')
    try:
        po,do=core.owners(p),core.owners(d)
        src=rows(p,[r['source']['id'] for r in ops]);old=rows(d,[r['dev']['id'] for r in ops])
        for op in ops:
            a,b=src[op['source']['id']],old[op['dev']['id']]
            if a['learner_id']!=po[op['uuid']]['id'] or b['learner_id']!=do[op['uuid']]['id'] or a['aptem_review_id']!=b['aptem_review_id']:
                raise RuntimeError('Review date ownership mismatch')
            if not isinstance(a['modern'],dict) or not isinstance(b['modern'],dict):raise RuntimeError('Review-date metadata is not an object')
            if {k:v for k,v in a['modern'].items() if k in KEYS}!=op['source']['data'] or {k:v for k,v in b['modern'].items() if k in KEYS}!=op['dev']['data']:
                raise RuntimeError('Review-date metadata changed after preview')
        folder=core.private_folder()
        (folder/'review-date-preimages.private.json').write_text(json.dumps({'operations':ops,'before':old}),encoding='utf-8')
        print(json.dumps({'updates':len(ops),'learners':len({r['uuid'] for r in ops}),'folder':str(folder)}),flush=True)
        if not(args.apply or args.rehearse):return
        d.rollback();d.execute('SET TRANSACTION ISOLATION LEVEL READ COMMITTED READ WRITE');d.execute("SET LOCAL lock_timeout='5s'")
        d.execute('LOCK TABLE "Learner".reviews IN SHARE ROW EXCLUSIVE MODE')
        if rows(d,list(old))!=old:raise RuntimeError('Target changed before date write')
        preserved=untouched(d);protected=core.protected_state(d)
        expected=dict(old)
        for op in ops:
            key=op['dev']['id']
            modern={k:v for k,v in old[key]['modern'].items() if k not in KEYS}|op['source']['data']
            d.execute('''UPDATE "Learner".reviews SET review_data=jsonb_set(review_data,'{aptem_modern}',%s,true) WHERE id=%s''',[Jsonb(modern),key])
            expected[key]={**old[key],'modern':modern}
        def verify():
            if rows(d,list(expected))!=expected or untouched(d)!=preserved or core.protected_state(d)!=protected:
                raise RuntimeError('Review dates or preserved history failed verification')
        verify()
        fresh=core.connect('production')
        try:
            if rows(fresh,list(src))!=src:raise RuntimeError('Source review dates changed')
        finally:fresh.close()
        if args.apply:d.commit();verify()
        else:d.rollback()
        status='COMMITTED_AND_VERIFIED' if args.apply else 'REHEARSED_ROLLED_BACK'
        (folder/'status.json').write_text(json.dumps({'status':status,'updates':len(ops)}))
        print(json.dumps({'status':status}),flush=True)
    finally:p.close();d.close()


if __name__=='__main__':main()
