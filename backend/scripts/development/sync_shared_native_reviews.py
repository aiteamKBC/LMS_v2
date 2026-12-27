"""Copy selected native review graphs without invoking meeting services."""
import argparse
import json
from pathlib import Path
from psycopg import sql
from psycopg.types.json import Jsonb
import sync_shared_learner_attendance as core

BOOK = ('Learner','coach_calendar_event')
INSTANCE = ('curriculum','review_instances')
ANSWERS = ('curriculum','review_instance_answers')
SIGNATURES = ('curriculum','review_instance_signatures')


def read(db, table, ids, key='id'):
    return {r['row']['id']:r['row'] for r in db.execute(sql.SQL('SELECT to_jsonb(t) row FROM {} t WHERE {}=ANY(%s)').format(sql.Identifier(*table),sql.Identifier(key)),[list(ids)])}


def hash_table(db, table, excluded=()):
    return db.execute(sql.SQL("SELECT count(*) n,md5(coalesce(string_agg(h,',' ORDER BY h),'')) hash FROM (SELECT md5(to_jsonb(t)::text) h FROM {} t WHERE NOT(id=ANY(%s))) x").format(sql.Identifier(*table)),[list(excluded)]).fetchone()


def save(db, table, row, update=False):
    relation = sql.Identifier(*table)
    columns = sql.SQL(',').join(sql.Identifier(k) for k in row if not(update and k=='id'))
    if update:
        query = sql.SQL('UPDATE {} SET ({})=(SELECT {} FROM jsonb_populate_record(NULL::{},%s)) WHERE id=%s RETURNING to_jsonb({}) row').format(relation,columns,columns,relation,sql.Identifier(table[1]))
        return db.execute(query,[Jsonb(row),row['id']]).fetchone()['row']
    query = sql.SQL('INSERT INTO {} ({}) SELECT {} FROM jsonb_populate_record(NULL::{},%s) RETURNING to_jsonb({}) row').format(relation,columns,columns,relation,sql.Identifier(table[1]))
    return db.execute(query,[Jsonb(row)]).fetchone()['row']


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--targets',required=True,type=Path)
    modes=parser.add_mutually_exclusive_group()
    modes.add_argument('--apply',action='store_true')
    modes.add_argument('--rehearse',action='store_true')
    args=parser.parse_args()
    targets=json.loads(args.targets.read_text())['native']
    ids={r['source_fact']['reviewInstanceId'] for r in targets}
    p,d=core.connect('production'),core.connect('development')
    try:
        po,do=core.owners(p),core.owners(d)
        uuid_by_instance={r['source_fact']['reviewInstanceId']:r['uuid'] for r in targets}
        instances=read(p,INSTANCE,ids)
        books=read(p,BOOK,{r['calendar_event_id'] for r in instances.values()})
        source_children={t:read(p,t,ids,'review_instance_id') for t in (ANSWERS,SIGNATURES)}
        if len(instances)!=len(ids):raise RuntimeError('Missing source review instance')
        coaches={}
        for r in d.execute('SELECT id,lower(trim(email)) email FROM curriculum.coaches'):
            coaches.setdefault(r['email'],[]).append(r['id'])
        old_books_by_key={r['event_key']:r for r in d.execute('SELECT id,event_key,learner_id FROM "Learner".coach_calendar_event')}
        instance_identity={(r['review_template_id'],r['learner_id'],r['occurrence_number']):r['id'] for r in d.execute('SELECT id,review_template_id,learner_id,occurrence_number FROM curriculum.review_instances')}
        prepared={}
        columns={r['column_name'] for r in d.execute("SELECT column_name FROM information_schema.columns WHERE table_schema='Learner' AND table_name='coach_calendar_event'")}
        for key,instance in instances.items():
            uuid=uuid_by_instance[key]
            if uuid not in po or uuid not in do or instance['learner_id']!=po[uuid]['id']:
                raise RuntimeError('Native review owner mismatch')
            source=books[instance['calendar_event_id']]
            if source['learner_id']!=po[uuid]['id'] or source['review_instance_id']!=key:
                raise RuntimeError('Native booking is not linked to the source review')
            if source['sync_state']!='synced':raise RuntimeError('Pending external booking is outside data-only scope')
            coach=coaches.get((source['owner_email'] or '').strip().lower(),[])
            if len(coach)!=1:raise RuntimeError('Native coach identity ambiguous')
            event_parts=source['event_key'].split(':')
            if len(event_parts)>1 and event_parts[1]==str(po[uuid]['id']):event_parts[1]=str(do[uuid]['id'])
            event_key=':'.join(event_parts)
            old=old_books_by_key.get(event_key)
            if old and old['learner_id']!=do[uuid]['id']:raise RuntimeError('Target booking belongs to another learner')
            wanted={k:v for k,v in source.items() if k in columns and k!='id'}
            wanted.update(learner_id=do[uuid]['id'],owner_coach_id=coach[0],event_key=event_key)
            target_id=instance_identity.get((instance['review_template_id'],do[uuid]['id'],instance['occurrence_number']),key)
            prepared[key]={'uuid':uuid,'instance':{**instance,'id':target_id,'learner_id':do[uuid]['id']},'booking':wanted,'old_booking_id':old['id'] if old else None}
        target_instances={r['instance']['id'] for r in prepared.values()}
        old_instances=read(d,INSTANCE,target_instances)
        for key,row in old_instances.items():
            wanted=next(r['instance'] for r in prepared.values() if r['instance']['id']==key)
            if row['learner_id']!=wanted['learner_id'] or row['review_template_id']!=wanted['review_template_id']:raise RuntimeError('Instance ID collision across learners')
        old_books=read(d,BOOK,[r['old_booking_id'] for r in prepared.values() if r['old_booking_id']])
        desired_children={}
        for t,rows in source_children.items():
            child_key='field_id' if t==ANSWERS else 'role'
            existing=read(d,t,target_instances,'review_instance_id')
            natural={(r['review_instance_id'],r[child_key]):r['id'] for r in existing.values()}
            desired_children[t]={}
            for source in rows.values():
                row=dict(source)
                row['review_instance_id']=prepared[source['review_instance_id']]['instance']['id']
                row['id']=natural.get((row['review_instance_id'],row[child_key]),row['id'])
                if t==ANSWERS:row['review_template_id']=instances[source['review_instance_id']]['review_template_id']
                desired_children[t][row['id']]=row
        old_children={t:read(d,t,set(rows)) for t,rows in desired_children.items()}
        for t,rows in old_children.items():
            for key,row in rows.items():
                if row['review_instance_id']!=desired_children[t][key]['review_instance_id']:raise RuntimeError('Review child ID collision')
                if t==SIGNATURES and row!=desired_children[t][key]:raise RuntimeError('Existing native signature differs')
        folder=core.private_folder()
        (folder/'native-preimages.private.json').write_text(json.dumps({'prepared':prepared,'old_instances':old_instances,'old_books':old_books,'children':{t[1]:v for t,v in source_children.items()},'old_children':{t[1]:v for t,v in old_children.items()}}),encoding='utf-8')
        print(json.dumps({'instances':len(ids),'new_instances':len(target_instances-set(old_instances)),'new_bookings':sum(r['old_booking_id'] is None for r in prepared.values()),'folder':str(folder)}),flush=True)
        if not(args.apply or args.rehearse):return
        d.rollback();d.execute('SET TRANSACTION ISOLATION LEVEL READ COMMITTED READ WRITE');d.execute("SET LOCAL lock_timeout='5s'")
        d.execute(sql.SQL('LOCK TABLE {} IN SHARE ROW EXCLUSIVE MODE').format(sql.SQL(',').join(sql.Identifier(*t) for t in (BOOK,INSTANCE,ANSWERS,SIGNATURES))))
        if read(d,INSTANCE,target_instances)!=old_instances or read(d,BOOK,old_books)!=old_books:raise RuntimeError('Development native review changed')
        before_hash={BOOK:hash_table(d,BOOK,old_books),INSTANCE:hash_table(d,INSTANCE,target_instances),**{t:hash_table(d,t,rows) for t,rows in desired_children.items()}}
        protected=core.protected_state(d)
        expected={t:{} for t in (BOOK,INSTANCE,ANSWERS,SIGNATURES)}
        for key,item in prepared.items():
            booking=dict(item['booking'])
            # The two foreign keys form a cycle: create the local booking first,
            # then its review instance, and set the reverse link before commit.
            if item['old_booking_id'] is None:
                booking['review_instance_id']=None
                saved_book=save(d,BOOK,booking)
            else:
                saved_book=old_books[item['old_booking_id']]
            instance={**item['instance'],'calendar_event_id':saved_book['id']}
            target_id=instance['id']
            expected[INSTANCE][target_id]=save(d,INSTANCE,instance,target_id in old_instances)
            booking={**item['booking'],'id':saved_book['id'],'review_instance_id':target_id}
            expected[BOOK][saved_book['id']]=save(d,BOOK,booking,True)
        for t,rows in desired_children.items():
            for key,source in rows.items():
                row=dict(source)
                expected[t][key]=save(d,t,row,key in old_children[t]) if old_children[t].get(key)!=row else row
        def verify():
            for t,rows in expected.items():
                if read(d,t,rows)!=rows or hash_table(d,t,rows)!=before_hash[t]:raise RuntimeError('Native graph or unrelated rows changed')
            if core.protected_state(d)!=protected:raise RuntimeError('Protected monthly history changed')
        verify()
        fresh=core.connect('production')
        try:
            if read(fresh,INSTANCE,ids)!=instances or read(fresh,BOOK,books)!=books or any(read(fresh,t,ids,'review_instance_id')!=rows for t,rows in source_children.items()):raise RuntimeError('Production native review changed')
        finally:fresh.close()
        (folder/'native-verified.private.json').write_text(json.dumps({t[1]:v for t,v in expected.items()}),encoding='utf-8')
        if args.apply:d.commit();verify()
        else:d.rollback()
        status='COMMITTED_AND_VERIFIED' if args.apply else 'REHEARSED_ROLLED_BACK'
        (folder/'status.json').write_text(json.dumps({'status':status}))
        print(json.dumps({'status':status}),flush=True)
    finally:p.close();d.close()


if __name__=='__main__':main()
