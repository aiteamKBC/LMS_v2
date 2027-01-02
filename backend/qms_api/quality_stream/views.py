"""Staff-only, explicit dispatch. No data is sent on GET or when saving a review."""
import json
import os
from uuid import UUID

import psycopg
from django.conf import settings
from django.db import DatabaseError
from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_POST
from login.permissions import require_access

from .backend import delivery_service
from .client import COLLECTIONS, StreamError
from .intake import check, load, metadata, verify_database
from .schema import SafetyError


def dispatch(action, asset_id, login_id):
    grant=load(asset_id,login_id)
    asset=grant.asset
    actor=UUID(grant.actor)

    def authorized(user, current, category):
        if (user,current,category)!=(actor,asset,grant.route):
            return False
        if load(asset_id,login_id)!=grant:
            return False
        route,revision,_=metadata(service.db,current,user)
        existing=service.db.execute("""SELECT requested_by_id,media_sha256 FROM quality_hub.quality_streamvideo
            WHERE source_kind=%s AND source_id=%s""",(current.kind,current.source_id)).fetchone()
        return (route,revision)==(grant.route,grant.revision) and (not existing or existing==(user,grant.digest))

    with delivery_service(authorize=authorized, open_media=grant.media) as service:
        check(verify_database(service.db)==grant.target,'target_mismatch')
        if asset.kind in ('general','recording'):
            from .reuse import publish
            if action=='submit':
                return publish(service,grant)
            if action=='refresh':
                return service.refresh(actor,asset)
        if action=='submit':
            return service.submit(actor,asset,verified_digest=grant.digest)
        if action=='refresh':
            return service.refresh(actor,asset)
        raise StreamError('invalid_action')


@never_cache
@require_access('super-admin')
@csrf_protect
@require_POST
def endpoint(request, action):
    if action not in ('submit','refresh'):
        return JsonResponse({'error':'unknown_action'},status=404)
    if (os.getenv('QUALITY_HUB_BUNNY_UPLOADS_ENABLED')!='true'
            or getattr(settings,'INTEGRATIONS_TEST_MODE',True)):
        return JsonResponse({'error':'uploads_disabled'},status=503)
    try:
        if request.content_type!='application/json' or not 0<int(request.META.get('CONTENT_LENGTH') or 0)<=128:
            raise ValueError()
        body=json.loads(request.body)
        if not isinstance(body,dict) or set(body)!={'asset_id'} or not isinstance(body['asset_id'],str):
            raise ValueError()
        asset_id=UUID(body['asset_id'])
        if not asset_id.int or str(asset_id)!=body['asset_id']:
            raise ValueError()
    except (ValueError,TypeError,UnicodeError):
        return JsonResponse({'error':'invalid_request'},status=400)
    try:
        result=dispatch(action,asset_id,request.login_account.id)
        status={'ready':200,'failed':409,'review':409}.get(result.state,202)
        return JsonResponse({'delivery_id':str(result.id),'collection':COLLECTIONS[result.category],
                             'state':result.state},status=status)
    except StreamError as exc:
        if str(exc)=='permission_required':
            return JsonResponse({'error':'permission_required'},status=403)
        if str(exc) in ('source_requires_review','source_changed','missing_or_changed_route',
                        'existing_provider_reference','duration_mismatch','reservation_changed'):
            return JsonResponse({'error':'source_requires_review'},status=409)
        return JsonResponse({'error':'delivery_unavailable'},status=503)
    except (SafetyError,DatabaseError,psycopg.Error,OSError,ValueError):
        return JsonResponse({'error':'delivery_unavailable'},status=503)
