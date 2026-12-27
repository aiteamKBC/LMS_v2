"""Reconcile due-review forms and signed evidence; production is read-only.

Match learner UUID, coach identity and event key, never cross-environment row IDs.
New rows use development sequences; existing signatures/revisions are preserved.
"""
import argparse
import copy
import json
from pathlib import Path
from collections import Counter
from psycopg import sql
from psycopg.types.json import Jsonb
import sync_shared_learner_attendance as core

OVERLAY = 'coach_imported_review_instance'
SIGNATURE = 'coach_migrated_review_signature'
REVISION = 'coach_migrated_review_revision'


def table(name):
    return sql.Identifier('Coach', name)


def read(db, name, ids, field='id'):
    return {r['row']['id']: r['row'] for r in db.execute(
        sql.SQL('SELECT to_jsonb(t) row FROM {} t WHERE {}=ANY(%s)').format(table(name), sql.Identifier(field)), [list(ids)])}


def fingerprint(db, name, excluded=()):
    return db.execute(sql.SQL("""SELECT count(*) n,md5(coalesce(string_agg(h,',' ORDER BY h),'')) hash
        FROM (SELECT md5(to_jsonb(t)::text) h FROM {} t WHERE NOT(id=ANY(%s))) x""").format(table(name)), [list(excluded)]).fetchone()


def unique(rows, key):
    result = {}
    for row in rows:
        value = key(row)
        if value in result:
            raise RuntimeError('Ambiguous semantic identity')
        result[value] = row
    return result


def prepare(p, d, ids, identity_map=None):
    identity_map=identity_map or {}
    po, do = core.owners(p), core.owners(d)
    source_owner = {r['id']: uuid for uuid, r in po.items() if uuid in do}
    source_review = {r['id']: r for r in p.execute('SELECT id,learner_id,aptem_review_id FROM "Learner".reviews')}
    dev_review = unique(d.execute('SELECT id,learner_id,aptem_review_id FROM "Learner".reviews'), lambda r:(r['learner_id'],r['aptem_review_id']))
    coaches = {}
    for row in d.execute('SELECT id,lower(trim(email)) email FROM curriculum.coaches'):
        coaches.setdefault(row['email'], []).append(row['id'])
    source = read(p, OVERLAY, ids)
    if len(source) != len(ids):
        raise RuntimeError('Requested source form disappeared')
    target_meta = unique(d.execute('SELECT id,learner_id,coach_id,event_key FROM "Coach".coach_imported_review_instance'), lambda r:(r['learner_id'],r['coach_id'],r['event_key']))
    by_id={r['id']:r for r in target_meta.values()}
    claimed={v:k for k,v in identity_map.items() if v is not None}
    mapped, existing_ids = {}, []
    for source_id, row in source.items():
        uuid = source_owner.get(row['learner_id'])
        if not uuid:
            raise RuntimeError('Form does not belong to a shared learner')
        learner = do[uuid]['id']
        coach = coaches.get((row['owner_email'] or '').strip().lower(), [])
        if len(coach) != 1:
            raise RuntimeError('Coach identity is not unambiguous')
        source_ref = source_review.get(row['source_review_id'])
        if row['source_review_id'] is not None and (not source_ref or source_ref['learner_id'] != row['learner_id']):
            raise RuntimeError('Source review ownership mismatch')
        target_ref = dev_review.get((learner,source_ref['aptem_review_id'])) if source_ref else None
        if source_ref and not target_ref:
            raise RuntimeError('Imported review reference missing')
        old_meta = target_meta.get((learner,coach[0],row['event_key']))
        if source_id in identity_map:
            forced=identity_map[source_id]
            if forced is not None:
                old_meta=by_id.get(forced)
                if not old_meta or old_meta['learner_id']!=learner or old_meta['coach_id']!=coach[0]:
                    raise RuntimeError('Historical identity map has a different owner or coach')
            elif old_meta and old_meta['id'] not in claimed:
                raise RuntimeError('New form would duplicate an existing occurrence')
            else:
                old_meta=None
        elif old_meta and old_meta['id'] in claimed:
            raise RuntimeError('Historical target is already reserved by another source form')
        if old_meta:
            existing_ids.append(old_meta['id'])
        wanted = {k:v for k,v in row.items() if k not in {'id','owner_email'}}
        wanted.update(learner_id=learner,coach_id=coach[0],source_review_id=target_ref['id'] if target_ref else None)
        mapped[source_id] = {'uuid':uuid,'source_id':source_id,'target_id':old_meta['id'] if old_meta else None,'wanted':wanted}
    before = read(d, OVERLAY, existing_ids)
    for item in mapped.values():
        old = before.get(item['target_id'])
        item['before'] = old
        item['wanted']['followup'] = old['followup'] if old else {}
    signatures = read(p, SIGNATURE, ids, 'overlay_id')
    old_signatures = read(d, SIGNATURE, existing_ids, 'overlay_id')
    sig_lookup = unique(old_signatures.values(), lambda r:(r['overlay_id'],r['role']))
    for row in signatures.values():
        old = sig_lookup.get((mapped[row['overlay_id']]['target_id'],row['role']))
        if old and any(row[k] != old[k] for k in ('signature','signer_email','signer_name','signed_at')):
            raise RuntimeError('An existing signature differs; preserve it for explicit resolution')
    revisions = read(p, REVISION, ids, 'overlay_id')
    old_revisions = read(d, REVISION, existing_ids, 'overlay_id')
    for source_id,target_id in identity_map.items():
        if target_id is None:continue
        old=before[target_id]
        if old['created_at']!=source[source_id]['created_at']:
            raise RuntimeError('Historical form creation identity differs')
        proofs=[r['snapshot'] for r in revisions.values() if r['overlay_id']==source_id]
        if not any(r.get('event_key')==old['event_key'] and r.get('source_review_id')==old['source_review_id']
                   and r.get('learner_id')==source[source_id]['learner_id'] and r.get('answers')==old['answers']
                   for r in proofs):
            raise RuntimeError('Source has no archived proof of the original development association')
    return {'forms':mapped,'signatures':signatures,'old_signatures':old_signatures,
            'revisions':revisions,'old_revisions':old_revisions}


def write_row(db, name, row, target_id=None):
    columns = sql.SQL(',').join(sql.Identifier(k) for k in row)
    relation = table(name)
    if target_id is None:
        statement = sql.SQL('INSERT INTO {} ({}) SELECT {} FROM jsonb_populate_record(NULL::{},%s) RETURNING id').format(relation,columns,columns,relation)
        return db.execute(statement,[Jsonb(row)]).fetchone()['id']
    statement = sql.SQL('UPDATE {} SET ({})=(SELECT {} FROM jsonb_populate_record(NULL::{},%s)) WHERE id=%s RETURNING id').format(relation,columns,columns,relation)
    return db.execute(statement,[Jsonb(row),target_id]).fetchone()['id']


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--source-ids',required=True,type=Path)
    parser.add_argument('--identity-map',type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--rehearse',action='store_true')
    mode.add_argument('--apply',action='store_true')
    args = parser.parse_args()
    ids = json.loads(args.source_ids.read_text())
    identity_map={int(k):v for k,v in json.loads(args.identity_map.read_text()).items()} if args.identity_map else {}
    p,d = core.connect('production'),core.connect('development')
    try:
        plan = prepare(p,d,ids,identity_map)
        folder = core.private_folder()
        (folder/'forms-preimages.private.json').write_text(json.dumps(plan),encoding='utf-8')
        changes = [v for v in plan['forms'].values() if v['before'] is None or {k:v['before'].get(k) for k in v['wanted']} != v['wanted']]
        changes.sort(key=lambda r:r['target_id'] is None)
        print(json.dumps({'forms':len(plan['forms']),'inserts':sum(v['before'] is None for v in changes),
            'updates':sum(v['before'] is not None for v in changes),'source_signatures':len(plan['signatures']),
            'source_revisions':len(plan['revisions']),'folder':str(folder)}),flush=True)
        if not(args.apply or args.rehearse):
            return
        source_fingerprints = {name:fingerprint(p,name) for name in (OVERLAY,SIGNATURE,REVISION)}
        d.rollback()
        d.execute('SET TRANSACTION ISOLATION LEVEL READ COMMITTED READ WRITE')
        d.execute("SET LOCAL lock_timeout='5s'")
        d.execute(sql.SQL('LOCK TABLE {} IN SHARE ROW EXCLUSIVE MODE').format(sql.SQL(',').join(table(n) for n in (OVERLAY,SIGNATURE,REVISION))))
        if prepare(p,d,ids,identity_map) != plan:
            raise RuntimeError('Development forms changed after preview')
        protected = core.protected_state(d)
        before_fingerprints = {OVERLAY:fingerprint(d,OVERLAY,[r['target_id'] for r in changes if r['target_id']]),
                               SIGNATURE:fingerprint(d,SIGNATURE),REVISION:fingerprint(d,REVISION)}
        mapping = {k:v['target_id'] for k,v in plan['forms'].items()}
        expected = {name:{} for name in (OVERLAY,SIGNATURE,REVISION)}
        inserted = {name:[] for name in (OVERLAY,SIGNATURE,REVISION)}
        accounts = {r['id']:(r['email'] or '').strip().lower() for r in d.execute('SELECT id,"Email" email FROM login."Login_accounts"')}
        for item in changes:
            target_id = write_row(d,OVERLAY,item['wanted'],item['target_id'])
            mapping[item['source_id']] = target_id
            expected[OVERLAY][target_id] = {**item['wanted'],'id':target_id}
            if item['target_id'] is None:inserted[OVERLAY].append(target_id)
        sig_lookup = {(r['overlay_id'],r['role']):r for r in plan['old_signatures'].values()}
        for source in plan['signatures'].values():
            target_id = mapping[source['overlay_id']]
            if (target_id,source['role']) in sig_lookup:
                continue
            row = {k:v for k,v in source.items() if k!='id'}
            row['overlay_id'] = target_id
            row['signer_account_link_id'] = row['signer_account_id'] if accounts.get(row['signer_account_id']) == row['signer_email'].strip().lower() else None
            key = write_row(d,SIGNATURE,row)
            expected[SIGNATURE][key] = {**row,'id':key}
            inserted[SIGNATURE].append(key)
        revision_lookup = {(r['overlay_id'],r['number']):r for r in plan['old_revisions'].values()}
        for source in plan['revisions'].values():
            target_id = mapping[source['overlay_id']]
            row = copy.deepcopy({k:v for k,v in source.items() if k!='id'})
            row['overlay_id'] = target_id
            form = plan['forms'][source['overlay_id']]['wanted']
            # Revisions may intentionally precede a later reassociation to a
            # different review of the SAME learner. Preserve that history;
            # never replace its old review reference with the current one.
            uuid = plan['forms'][source['overlay_id']]['uuid']
            source_learner = core.owners(p)[uuid]['id']
            if row['snapshot'].get('learner_id') != source_learner:
                raise RuntimeError('Historical snapshot belongs to a different learner')
            row['snapshot']['learner_id'] = form['learner_id']
            historic_id = row['snapshot'].get('source_review_id')
            if historic_id is not None:
                historic = p.execute('SELECT learner_id,aptem_review_id FROM "Learner".reviews WHERE id=%s',[historic_id]).fetchone()
                if not historic or historic['learner_id'] != source_learner:
                    raise RuntimeError('Historical review owner differs')
                candidates = d.execute('SELECT id FROM "Learner".reviews WHERE learner_id=%s AND aptem_review_id=%s',[form['learner_id'],historic['aptem_review_id']]).fetchall()
                if len(candidates)!=1:
                    raise RuntimeError('Historical review reference is ambiguous')
                row['snapshot']['source_review_id'] = candidates[0]['id']
            if accounts.get(row['actor_account_id']) != row['actor_email'].strip().lower():
                raise RuntimeError('Revision actor account identity differs')
            old = revision_lookup.get((target_id,row['number']))
            if old:
                if {k:old[k] for k in row} != row:
                    raise RuntimeError('Historical revision differs')
                continue
            key = write_row(d,REVISION,row)
            expected[REVISION][key] = {**row,'id':key}
            inserted[REVISION].append(key)
        def verify():
            for name, rows in expected.items():
                if read(d,name,rows) != rows:
                    raise RuntimeError('Saved review graph differs from source')
                excluded = list(rows) if name==OVERLAY else inserted[name]
                if fingerprint(d,name,excluded) != before_fingerprints[name]:
                    raise RuntimeError('Unrelated or existing signed evidence changed')
            if core.protected_state(d) != protected:
                raise RuntimeError('Signed monthly history changed')
        verify()
        fresh = core.connect('production')
        try:
            if any(fingerprint(fresh,n)!=h for n,h in source_fingerprints.items()):
                raise RuntimeError('Production review graph changed')
        finally:fresh.close()
        (folder/'forms-verified.private.json').write_text(json.dumps({'mapping':mapping,'expected':expected}),encoding='utf-8')
        if args.apply:
            d.commit()
            verify()
        else:d.rollback()
        status = 'COMMITTED_AND_VERIFIED' if args.apply else 'REHEARSED_ROLLED_BACK'
        summary = {'status':status,'inserted':{k:len(v) for k,v in inserted.items()},'updated_forms':sum(v['before'] is not None for v in changes)}
        (folder/'status.json').write_text(json.dumps(summary))
        print(json.dumps(summary),flush=True)
    finally:
        p.close();d.close()


if __name__=='__main__':
    main()
