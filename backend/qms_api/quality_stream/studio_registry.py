"""Register reviewed evidence in the installed schema. No permission or rubric mutations."""
from dataclasses import asdict
import json
import os
import time
from uuid import UUID, uuid5

from psycopg import sql

from ..video.core import digest
from .intake import GENERAL, Approval, check, content, load, metadata, private_root, verify_database
from .service import Asset
from .studio_media import PROFILE, prepare_media

SOURCE='qh_reviewed_mp4'
NS=UUID('ca4cb131-a9fd-4f49-932c-434524cf37c7')


def stable(*parts):
    return uuid5(NS,digest(*parts))


def validate(db, p, target, actor, login_id):
    check(verify_database(db)==target,'target_mismatch')
    check(actor.int and 0<login_id<2**63 and db.execute("""
        SELECT 1 FROM quality_hub.quality_user
        WHERE id=%s AND is_active AND (is_staff OR is_superuser)""",(actor,)).fetchone(),
        'inactive_or_unknown_staff')
    if p.cuts:
        # The existing version is a reference for human evidence, never a published score.
        row=db.execute("""SELECT status FROM quality_hub.quality_reviewrubric
            WHERE version=%s AND source_type='session_report'""",(p.rubric,)).fetchone()
        check(row and row[0] in ('proposed','confirmed'),'unknown_session_rubric')
        return row[0]
    return 'none'


def ensure(db, table, key, **values):
    """Fixed internal identifiers, bound data. Insert or compare every immutable field."""
    tbl=sql.Identifier('quality_hub','quality_'+table)
    fields=sql.SQL(',').join(map(sql.Identifier,values))
    params=tuple(values.values())
    row=db.execute(sql.SQL('INSERT INTO {} (id,{}) VALUES (%s,{}) '
                           'ON CONFLICT (id) DO NOTHING RETURNING id').format(
        tbl,fields,sql.SQL(',').join([sql.Placeholder()]*len(values))),(key,*params)).fetchone()
    if not row:
        existing=db.execute(sql.SQL('SELECT {} FROM {} WHERE id=%s FOR SHARE').format(
            fields,tbl),(key,)).fetchone()
        check(existing==params,'changed_review_or_source')
    return key


def register(db, p, actor):
    if not p.session:
        check(not db.execute("""SELECT 1 FROM quality_hub.quality_recording
            WHERE provider=%s AND source_version=%s""",(SOURCE,p.sha)).fetchone(),
            'recording_cannot_be_general')
        return [Asset('general',uuid5(GENERAL,p.sha))]
    check(not db.execute("""SELECT 1 FROM quality_hub.quality_streamvideo
        WHERE media_sha256=%s AND source_kind<>'recording'""",(p.sha,)).fetchone(),
        'source_already_classified')
    sid=ensure(db,'interaction',stable('session',p.sha),source_system=SOURCE,source_key=p.sha,
               kind='session',starts_at=p.started)
    ensure(db,'session',sid,session_type=p.session)
    rec=stable('recording',p.sha)
    created=db.execute("""INSERT INTO quality_hub.quality_recording
        (id,interaction_id,provider,object_key,source_version,duration_ms,access_state,checked_at)
        VALUES (%s,%s,%s,%s,%s,%s,'verified',now()) ON CONFLICT (id) DO NOTHING RETURNING id""",
        (rec,sid,SOURCE,'sha256/'+p.sha,p.sha,p.ms)).fetchone()
    if not created:
        check(db.execute("""SELECT 1 FROM quality_hub.quality_recording WHERE
            id=%s AND interaction_id=%s AND provider=%s AND object_key=%s AND source_version=%s
            AND duration_ms=%s AND access_state='verified' FOR SHARE""",
            (rec,sid,SOURCE,'sha256/'+p.sha,p.sha,p.ms)).fetchone(),'recording_unavailable')
    assets=[]
    if p.cuts:
        tx=ensure(db,'transcript',stable('transcript',rec),interaction_id=sid,recording_id=rec,
                  source_system=SOURCE,source_key=p.sha,revision=1,fingerprint=p.transcript)
        # Persist the approved passages only. Ordinals are stable start offsets in ms.
        for cut in p.cuts:
            a,b=cut.start,cut.end
            seg=ensure(db,'transcriptsegment',stable('segment',tx,a,b),
                       transcript_id=tx,ordinal=a,start_ms=a,end_ms=b,body=cut.text)
            fp=digest('human-review-v1',tx,a,b,cut.polarity,p.rubric,actor)
            analysis=ensure(db,'analysis',stable('analysis',fp),interaction_id=sid,transcript_id=tx,
                rubric_version=p.rubric,fingerprint=fp,model='human-review',prompt_version='review-v1')
            quote=ensure(db,'evidencequote',stable('quote',analysis),analysis_id=analysis,
                         transcript_id=tx,segment_id=seg,start_ms=a,end_ms=b)
            clip=ensure(db,'videoclip',stable('clip',rec,a,b),recording_id=rec,
                interaction_id=sid,duration_ms=p.ms,start_ms=a,end_ms=b,profile_key=PROFILE,
                sentence_complete=True,automatic=True)
            ensure(db,'moment',stable('moment',clip),analysis_id=analysis,moment_key=digest(clip),
                polarity=cut.polarity,transcript_id=tx,quote_id=quote,quote_start_ms=a,quote_end_ms=b,
                clip_id=clip,recording_id=rec,interaction_id=sid,clip_start_ms=a,clip_end_ms=b)
            assets.append(Asset('clip',clip))
    if p.full:
        assets.append(Asset('recording',rec))
    return assets


def issue(db, target, asset, name, sha, actor, login_id, hours, category, revision):
    # Pin the approved digest before the grant file becomes visible to the existing
    # dispatcher. In particular, a same-duration replacement cannot be approved.
    actual,ms=content(name)
    check(actual==sha,'source_changed')
    route,current,expected=metadata(db,asset,actor)
    check((route,current)==(category,revision) and
          (expected is None or abs(ms-expected)<=250),'source_changed')
    grant=Approval(target,str(asset.source_id),asset.kind,str(actor),login_id,route,revision,
                   name,sha,ms,int(time.time())+hours*3600)
    dst=private_root()/f'{asset.source_id}.json'
    fd=os.open(dst,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,'w',encoding='utf-8') as stream:
        json.dump(asdict(grant),stream,sort_keys=True)
    return grant


def stage(db, p, target, actor, login_id, hours):
    check(1<=hours<=168,'invalid_hours')
    validate(db,p,target,actor,login_id)
    # A repeated batch may run after an FFmpeg upgrade. Reuse exactly the
    # already approved bytes for this source, never a new encode with the same ID.
    cached=[]
    for cut in p.cuts:
        uid=stable('clip',stable('recording',p.sha),cut.start,cut.end)
        if not (private_root()/f'{uid}.json').exists():
            break
        grant=load(uid,login_id)
        check((grant.target,grant.actor,grant.route,grant.kind)==
              (target,str(actor),cut.polarity,'clip'),'approval_conflict')
        check(content(grant.filename)==(grant.digest,grant.duration_ms),'source_changed')
        cached.append((grant.filename,grant.digest))
    if cached and len(cached)==len(p.cuts):
        check(content(p.filename)==(p.sha,p.ms),'source_changed')
        media=cached+([(p.filename,p.sha)] if p.full else [])
    else:
        media=prepare_media(p)
    validate(db,p,target,actor,login_id)
    expected=[c.polarity for c in p.cuts]+([p.full_route] if p.full else [])
    grants=[]
    revisions=[]
    with db.transaction():
        db.execute("SET LOCAL lock_timeout='2s'")
        db.execute("SET LOCAL statement_timeout='10s'")
        db.execute('SET LOCAL search_path=pg_catalog')
        assets=register(db,p,actor)
        for asset,category,(_,checksum) in zip(assets,expected,media,strict=True):
            route,revision,_=metadata(db,asset,actor)
            check(route==category,'unexpected_collection')
            rows=db.execute("""SELECT source_kind,source_id,requested_by_id,category,media_sha256
                FROM quality_hub.quality_streamvideo WHERE media_sha256=%s OR
                (source_kind=%s AND source_id=%s)""",(checksum,asset.kind,asset.source_id)).fetchall()
            check(not rows or rows==[(asset.kind,asset.source_id,actor,route,checksum)],
                  'conflicting_reservation')
            previous=None
            if (private_root()/f'{asset.source_id}.json').exists():
                previous=load(asset.source_id,login_id)
                check((previous.target,previous.actor,previous.asset,previous.digest,
                       previous.route,previous.revision)==
                      (target,str(actor),asset,checksum,route,revision),'approval_conflict')
            grants.append(previous)
            revisions.append(revision)
    # Never hold database locks during file verification or Bunny requests. On interruption,
    # a repeat can recover unchanged rows. Do not silently extend expired or revoked grants.
    for i,(asset,(name,checksum)) in enumerate(zip(assets,media,strict=True)):
        if grants[i] is None:
            grants[i]=issue(db,target,asset,name,checksum,actor,login_id,hours,expected[i],revisions[i])
        check(grants[i].asset==asset and grants[i].digest==checksum,'source_changed')
    return grants
