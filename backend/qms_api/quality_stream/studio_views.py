"""Staff library. No upload on mount, no client-selected file, GUID, destination or stream URL."""
from contextlib import closing
from hashlib import sha256
import json
import os
import time
from uuid import UUID

from django.conf import settings
from django.db import connections, DatabaseError
from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_POST
from login.permissions import require_access
import psycopg

from . import schema,source_schema
from .client import BunnyClient, COLLECTIONS, QUALITY_HUB_LIBRARY_ID, StreamError
from .intake import check, load, private_root, metadata
from .views import dispatch
from .reuse import visible_links, recheck

# Only the known silent five-second synthetic check is visible to all super-admins.
SMOKE='054ddf20cd2fa3c8e018ec23823e3c1f343a8b20c918f83ae9135cd063fc629b'
DEMO=UUID('d7629630-184a-5e3c-9851-f957794abc7b')


def configured():
    key=os.environ.get('QUALITY_HUB_BUNNY_EMBED_TOKEN_KEY','')
    api=os.environ.get('QUALITY_HUB_BUNNY_API_KEY','')
    return bool(not getattr(settings,'INTEGRATIONS_TEST_MODE',True) and api and
                os.environ.get('QUALITY_HUB_BUNNY_LIBRARY_ID')==str(QUALITY_HUB_LIBRARY_ID)
                and os.environ.get('QUALITY_HUB_BUNNY_PRIVATE_CONFIRMED')=='true'
                and len(key)>=16 and key.strip()==key and key!=api)


def can_send():
    return configured() and os.environ.get('QUALITY_HUB_BUNNY_UPLOADS_ENABLED')=='true'


def connection():
    db=connections['default']
    check(db.vendor=='postgresql' and db.get_autocommit() and not db.in_atomic_block,'db_unavailable')
    db.ensure_connection()
    return db.connection


def approvals(target,login_id,only=None):
    found={}
    try:
        root=private_root()
        candidates=[root/f'{only}.json'] if only else root.glob('????????-????-????-????-????????????.json')
        for path in candidates:
            try:
                key=UUID(path.stem)
                grant=load(key,login_id)
                if grant.target==target and grant.asset_id==path.stem:
                    found[key]=grant
            except (ValueError,StreamError):
                continue
    except (OSError,StreamError):
        pass
    return found


def catalogue(db,login_id,only=None):
    target=schema.target(db)
    grants=approvals(target,login_id,only)
    owner=None
    # Optional persistent owner-only playback after temporary upload approvals expire.
    binding=os.environ.get('QUALITY_HUB_STUDIO_OWNER','').split('|')
    if len(binding)==3 and binding[:2]==[target,str(login_id)]:
        owner=UUID(binding[2])
    keys=list(grants)
    if only in (None,DEMO):
        keys.append(DEMO)
    with db.transaction():
        db.execute('SET TRANSACTION READ ONLY')
        db.execute("SET LOCAL statement_timeout='4s'")
        rows=db.execute("""
        SELECT v.source_id,v.source_kind,v.category,v.state,v.media_sha256,v.requested_by_id,
               v.video_id,v.collection_id,v.created_at,
               CASE WHEN c.id IS NOT NULL THEN c.end_ms-c.start_ms ELSE r.duration_ms END,
               c.start_ms,i.starts_at,s.session_type
        FROM quality_hub.quality_streamvideo v
        JOIN quality_hub.quality_user u ON u.id=v.requested_by_id
        LEFT JOIN quality_hub.quality_videoclip c ON c.id=v.clip_id
        LEFT JOIN quality_hub.quality_recording r ON r.id=coalesce(v.recording_id,c.recording_id)
        LEFT JOIN quality_hub.quality_interaction i ON i.id=r.interaction_id
        LEFT JOIN quality_hub.quality_session s ON s.id=i.id
        WHERE v.library_id=857938 AND u.is_active AND (u.is_staff OR u.is_superuser)
          AND (v.source_id=ANY(%s::uuid[]) OR v.requested_by_id=%s)
          AND (%s::uuid IS NULL OR v.source_id=%s)
          AND v.category=quality_hub.qh_stream_category(v.source_kind,v.source_id)
          AND (v.state<>'ready' OR v.source_kind<>'clip' OR
               (c.state='ready' AND c.library_key='857938' AND c.video_key=v.video_id::text))
        ORDER BY v.created_at DESC LIMIT 2001
        """,(keys,owner,only,only)).fetchall()
    check(len(rows)<=2000,'narrow_library_scope')
    items={}
    for uid,kind,category,state,sha,actor,video,collection,created,ms,offset,started,session in rows:
        demo=(uid==DEMO and sha==SMOKE and kind=='general' and category=='general' and state=='ready')
        grant=grants.get(uid)
        allowed=grant and (grant.kind,grant.route,grant.digest,grant.actor)==(
            kind,category,sha,str(actor))
        if not (demo or allowed or actor==owner):
            continue
        label={'progress_review':'Progress review','monthly_coaching':'Monthly coaching',
               'coaching_session':'Coaching session','live_session':'Live session'}.get(session)
        item=dict(session=label,id=str(uid),category=category,state=state,demo=demo,
                  duration=5000 if demo else ms or (grant.duration_ms if allowed else None),
                  offset=offset,created=created.isoformat(),started=started.isoformat() if started else None,
                  checkable=bool(allowed and state in ('creating','processing') and configured()))
        item.update(origin='hub',library='Quality Hub',libraryId='857938',
                    videoId=str(video) if video else None,collectionId=str(collection),playable=configured())
        items[uid]=(item,video,collection)
    items.update(visible_links(db,login_id,only))
    # Only consider approvals without a ledger row. Never present revoked deliveries
    # or failed/review reservations as a fresh upload opportunity.
    missing=list(grants.keys()-items.keys())
    if missing and source_schema.present(db):
        mapped={row[0] for row in db.execute("""SELECT source_id FROM quality_hub.quality_video_source_map
             WHERE source_id=ANY(%s::uuid[])""",(missing,)).fetchall()}
        missing=[uid for uid in missing if uid not in mapped]
    if missing:
        seen={r[0] for r in db.execute("""SELECT source_id FROM quality_hub.quality_streamvideo
            WHERE source_id=ANY(%s::uuid[])""",(missing,)).fetchall()}
        for uid in missing:
            if uid in seen:
                continue
            grant=grants[uid]
            try:
                route,revision,_=metadata(db,grant.asset,UUID(grant.actor))
            except StreamError:
                continue
            if (route,revision)==(grant.route,grant.revision):
                items[uid]=(dict(id=str(uid),state='approved',category=route,demo=False,
                    duration=grant.duration_ms,offset=None,created=None,started=None,checkable=False),
                    None,None)
    return items


def respond(action,login_id,uid):
    db=connection()
    items=catalogue(db,login_id,uid)
    if action=='list':
        videos=sorted([i[0] for i in items.values()],key=lambda x:x.get('created') or '',reverse=True)
        return dict(videos=videos,loginId=str(login_id),player=configured(),upload=can_send(),
                    mapReady=source_schema.present(db))
    check(uid in items)
    item,video,collection=items[uid]
    if item.get('origin')=='external':
        check(action in ('play','check'))
        return recheck(db,login_id,uid,items[uid],action=='play')
    if action=='upload':
        check(item['state']=='approved' and (item['category'] in ('live','coaching') or can_send()))
        result=dispatch('submit',uid,login_id)
        return dict(state=result.state)
    if action=='check':
        check(item['checkable'])
        result=dispatch('refresh',uid,login_id)
        return dict(state=result.state)
    check(action=='play' and configured() and item['state']=='ready' and video)
    with closing(BunnyClient.from_env()) as client:
        check(client.status(video,collection)==4,'not_ready')
    check(catalogue(db,login_id,uid).get(uid)==items[uid])
    expires=int(time.time())+120
    key=os.environ['QUALITY_HUB_BUNNY_EMBED_TOKEN_KEY']
    token=sha256(f'{key}{video}{expires}'.encode()).hexdigest()
    return dict(url=f'https://player.mediadelivery.net/embed/{QUALITY_HUB_LIBRARY_ID}/{video}'
                    f'?token={token}&expires={expires}')


@never_cache
@require_access('super-admin')
@csrf_protect
@require_POST
def endpoint(request,action):
    if action not in ('list','check','play','upload'):
        return JsonResponse({'error':'unknown_action'},status=404)
    try:
        if (request.GET or request.content_type!='application/json' or
                not 0<int(request.META.get('CONTENT_LENGTH') or 0)<=128):
            raise ValueError
        body=json.loads(request.body)
        uid=None
        if action=='list':
            if body!={}:
                raise ValueError
        else:
            if not isinstance(body,dict) or set(body)!={'id'} or not isinstance(body['id'],str):
                raise ValueError
            uid=UUID(body['id'])
            if not uid.int or str(uid)!=body['id']:
                raise ValueError
    except (ValueError,TypeError,UnicodeError):
        return JsonResponse({'error':'invalid_request'},status=400)
    try:
        return JsonResponse(respond(action,request.login_account.id,uid))
    except StreamError as exc:
        if str(exc)=='permission_required':
            return JsonResponse({'error':'not_permitted'},status=403)
        if str(exc)=='not_ready':
            return JsonResponse({'error':'not_ready'},status=409)
    except (DatabaseError,psycopg.Error,schema.SafetyError,ValueError,KeyError,OSError):
        pass
    return JsonResponse({'error':'library_unavailable'},status=503)
