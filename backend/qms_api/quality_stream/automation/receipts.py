"""Bounded GET-only receipt reconciliation. No Qwen, Graph download or ECS calls."""
from contextlib import closing
import os
from time import time
from uuid import UUID

from django.db import connections

from . import publish, runner, server, sources
from ..client import BunnyClient, QUALITY_HUB_LIBRARY_ID, StreamError
from ..intake import check, verify_database
from ..service import Asset, StreamService

LEASE = 300
COOLDOWN = 300
MAX_CHECKS = 48
BATCH = 4


def _policy(cfg):
    server.role('receipts')
    check(cfg['mode']=='deliver' and os.getenv(server.PREFIX+'RECEIPTS_ENABLED')=='true',
          'receipts_disabled')
    check(os.getenv('QUALITY_HUB_BUNNY_PRIVATE_CONFIRMED')=='true' and
          os.getenv('QUALITY_HUB_BUNNY_LIBRARY_ID')==str(QUALITY_HUB_LIBRARY_ID),
          'wrong_receipt_library')
    check(not os.getenv('QUALITY_HUB_BUNNY_API_KEY') and
          not os.getenv('QUALITY_HUB_BUNNY_EMBED_TOKEN_KEY') and
          os.getenv('QUALITY_HUB_BUNNY_UPLOADS_ENABLED')!='true' and
          os.getenv('QUALITY_HUB_AUTO_DELIVERY')!='true', 'isolate_receipt_credentials')
    key = os.getenv('QUALITY_HUB_BUNNY_RECEIPTS_READ_KEY','')
    check(key and key.strip()==key, 'receipt_read_key_required')
    owner = publish.bound_owner(cfg['target'])
    expected = runner.token([os.environ['QUALITY_HUB_STUDIO_OWNER'],cfg['target'],cfg['since'],
                             cfg['collection'],cfg['coach'],runner.clips.PROMPT])
    check(cfg['binding']==expected, 'receipt_owner_changed')
    return owner, key


class _StatusClient(BunnyClient):
    """Permit only the existing strict Get Video transport."""
    def _request(self, method, path, **kwargs):
        check(method=='GET' and path.startswith('videos/') and not kwargs, 'receipt_get_only')
        check(str(UUID(path[7:]))==path[7:], 'invalid_receipt_id')
        return super()._request(method, path)


def _database(target):
    handle = connections['default']
    check(handle.vendor=='postgresql' and not handle.in_atomic_block and handle.get_autocommit(),
          'dedicated_autocommit_connection_required')
    check(not handle.settings_dict.get('OPTIONS',{}).get('assume_role'), 'dedicated_connection_role_required')
    handle.ensure_connection()
    db = handle.connection
    check(verify_database(db)==target,'wrong_target')
    return db


def _refresh(cfg, row, gate):
    """Verify an existing automatic clip and resolve its current receipt.

    The service rechecks identity after GET and applies only processing→ready
    or processing→failed. No creating, reserved or review asset is resubmitted.
    """
    owner, key = _policy(cfg)
    asset = Asset('clip', UUID(row['id']))
    category = row['category']
    source = sources.get(cfg,row['source'],row['video'])
    check(source['rev']==row['rev'],'changed_source')
    db = _database(cfg['target'])
    saved = db.execute("""
        SELECT v.media_sha256, v.state
        FROM quality_hub.quality_streamvideo v
        JOIN quality_hub.quality_videoclip c ON c.id=v.clip_id
        JOIN quality_hub.quality_moment m ON m.clip_id=c.id
        JOIN quality_hub.quality_transcript t ON t.id=m.transcript_id
        JOIN quality_hub.quality_interaction i ON i.id=c.interaction_id
        WHERE v.source_kind='clip' AND v.source_id=%s AND v.requested_by_id=%s
          AND v.category=%s AND v.library_id=857938 AND t.fingerprint=%s
          AND i.starts_at=%s AND c.start_ms=%s AND c.end_ms=%s LIMIT 2""",
        (asset.source_id,owner[0],category,source['tx'],source['started'],
         row['start_ms'], row['end_ms'])).fetchall()
    if len(saved)!=1 or saved[0][1] not in ('processing','ready'):
        return 'hold'
    checksum = saved[0][0]

    def authorize(actor, requested, destination):
        gate()
        check(_policy(cfg)==(owner,key) and actor==owner[0] and requested==asset and
              destination==category, 'receipt_changed')
        check(sources.get(cfg,row['source'],row['video'])['rev']==row['rev'],'changed_source')
        publish._verify_clip(db, owner, asset, category, checksum, require_row=True)
        return True

    with closing(_StatusClient(QUALITY_HUB_LIBRARY_ID,key)) as client:
        service = StreamService(db,authorize=authorize,open_media=publish._never,client=client)
        return service.refresh(owner[0],asset).state


def drain():
    server.role('receipts')
    check(os.getenv(server.PREFIX+'RECEIPTS_ENABLED')=='true' and
          os.getenv(server.PREFIX+'MODE')=='deliver','receipts_disabled')
    store, state, etag, cfg = server.read()
    if state['paused']:
        return {'state':'paused'}
    _policy(cfg)
    now = int(time())
    # Never compete with the model worker. Expired model claims are resolved
    # by the dispatcher, including claims interrupted mid-send.
    if state['claim'] or state.get('receipt_until',0)>now:
        return {'state':'busy'}
    if state.get('receipt_after',0)>now:
        return {'state':'cooldown'}
    with server.workspace(state,cfg) as (db,_):
        rows = db.execute("""
            SELECT o.id,o.checks,o.category,o.start_ms,o.end_ms,j.video,j.source,j.rev
            FROM outputs o JOIN jobs j ON j.video=o.video
            WHERE o.state IN ('processing','reconcile')
            ORDER BY o.checks,o.created,o.id LIMIT ?""",(BATCH,)).fetchall()
        if not rows:
            return {'state':'idle'}
        # An atomic marker guards against simultaneous invocations and expiry.
        state['receipt_until'] = now+LEASE
        state['receipt_after'] = now+COOLDOWN
        etag = store.save(state,etag)

        def gate():
            check(time()<state['receipt_until']-15,'receipt_lease_expiring')
            latest, tag = store.read()
            check(etag==tag and not latest['paused'],'receipt_state_changed')

        completed = held = checked = 0
        for row in rows:
            if time()>=state['receipt_until']-55:
                break
            gate()
            try:
                status = _refresh(cfg,row,gate)
            except StreamError as exc:
                status = 'hold' if str(exc) in (
                    'changed_source','wrong_video_guid','wrong_video_collection',
                    'wrong_video_library','ambiguous_clip','source_changed',
                    'receipt_changed','conflicting_reservation') else 'processing'
            except Exception:
                status = 'processing'
            if status not in ('processing','ready') or (status=='processing' and row['checks']+1>=MAX_CHECKS):
                status = 'hold'
            # A crash after the DB transition is safe. Subsequent invocations
            # re-read the reservation and only GET the already known video.
            db.execute('UPDATE outputs SET state=?,checks=checks+1 WHERE id=?',(status,row['id']))
            checked += 1
            held += int(status=='hold')
            completed += int(status=='ready')
            server.write_rows(state,db)
            etag = store.save(state,etag)
        state['receipt_until'] = 0
        store.save(state,etag)
        return dict(state='checked',checked=checked,ready=completed,held=held)
