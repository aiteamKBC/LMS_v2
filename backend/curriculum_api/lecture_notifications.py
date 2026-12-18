"""Authenticate provider callbacks. Never trust a callback's URL, lecturer or file."""
from hashlib import sha256
import hmac
import json
import logging
import os
import re
from uuid import UUID

from django.core.exceptions import RequestDataTooBig
from django.db import connection, transaction, DatabaseError
from django.http import HttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

log = logging.getLogger(__name__)
GRAPH_PATH = '/curriculum_api/lecture-events/graph/'
MAX_BODY = 512 * 1024


def fingerprint(*values):
    return sha256(json.dumps(values, separators=(',', ':')).encode()).hexdigest()


def _body(request):
    if request.content_type != 'application/json':
        raise ValueError
    if int(request.META.get('CONTENT_LENGTH') or 0) > MAX_BODY or len(request.body) > MAX_BODY:
        raise RequestDataTooBig
    value = json.loads(request.body)
    if not isinstance(value, dict):
        raise ValueError
    return value


def _save(cursor, key, series, kind, asset=None):
    if series.startswith('review:'):
        cursor.execute("""INSERT INTO "Coach".review_events(event_key,binding)
            VALUES (%s,%s) ON CONFLICT DO NOTHING""", [key, series])
        if kind == 'lifecycle':
            cursor.execute("""UPDATE "Coach".review_watch SET next_check=now() WHERE binding=%s""", [series])
            cursor.execute("""UPDATE "Coach".review_automation SET next_scan=now() WHERE singleton""")
        return
    cursor.execute("""INSERT INTO "Feedback".lecture_events(event_key,series_id,kind,asset_id)
        VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING""", [key, series, kind, asset])


def _receive_graph(cursor, item, tenant):
    if not isinstance(item, dict) or not tenant or item.get('tenantId') != tenant:
        return False
    state = item.get('clientState')
    if not isinstance(state, str) or not 1 <= len(state) <= 128:
        return False
    try:
        sid = UUID(str(item.get('subscriptionId')))
    except ValueError:
        return False
    cursor.execute("""SELECT s.series_id,s.kind,s.state_hash,r.graph_on FROM "Feedback".lecture_subscriptions s
        JOIN "Feedback".lecture_runtime r ON r.singleton
        WHERE s.subscription_id=%s AND s.expires_at>now()-interval '4 hours'""", [sid])
    row = cursor.fetchone()
    if not row:
        from coach_api.calendar_notification_pilot import receive
        return receive(cursor, sid, fingerprint(state), item)
    if not hmac.compare_digest(row[2], fingerprint(state)):
        return False
    series, kind, _, lecture_on = row
    if series.startswith('review:'):
        cursor.execute('SELECT graph_on FROM "Coach".review_automation WHERE singleton')
        if cursor.fetchone() != (True,):
            return False
    elif not lecture_on:
        return False
    lifecycle = item.get('lifecycleEvent')
    if lifecycle in ('subscriptionRemoved', 'reauthorizationRequired', 'missed'):
        if lifecycle == 'subscriptionRemoved':
            cursor.execute('DELETE FROM "Feedback".lecture_subscriptions WHERE subscription_id=%s', [sid])
        else:
            cursor.execute('UPDATE "Feedback".lecture_subscriptions SET renew_at=now() WHERE subscription_id=%s', [sid])
        if not series.startswith('review:'):
            cursor.execute('UPDATE "Feedback".lecture_runtime SET next_renewal=now() WHERE singleton')
        _save(cursor, fingerprint(str(sid), lifecycle, item.get('subscriptionExpirationDateTime')), series, 'lifecycle')
        return True
    resource = item.get('resource')
    if item.get('changeType') != 'created' or not isinstance(resource, str) or not resource:
        return False
    # Subscription is scoped to one meeting. Fetch only from our stored series,
    # even when a Graph resource uses the OData parenthesised representation.
    _save(cursor, fingerprint(series, kind, resource), series, 'graph')
    return True


@csrf_exempt
@require_POST
def graph(request):
    if 'validationToken' in request.GET:
        token = request.GET['validationToken']
        if not token or len(token) > 4096:
            return HttpResponse(status=400)
        return HttpResponse(token, content_type='text/plain; charset=utf-8',
                            headers={'X-Content-Type-Options': 'nosniff', 'Cache-Control': 'no-store'})
    try:
        items = _body(request).get('value')
        if not isinstance(items, list) or not 1 <= len(items) <= 100:
            return HttpResponse(status=400)
        from coach_api.views import get_graph_settings
        tenant = get_graph_settings()['tenant_id']
        with transaction.atomic(), connection.cursor() as cursor:
            valid = sum(_receive_graph(cursor, item, tenant) for item in items)
        return HttpResponse(status=202 if valid else 403)
    except (ValueError, RequestDataTooBig, RecursionError):
        return HttpResponse(status=400)
    except DatabaseError:
        log.warning('Lecture inbox temporarily unavailable for Graph.')
        return HttpResponse(status=503)


def _signed(request, secret):
    signature = request.headers.get('X-BunnyStream-Signature', '')
    return bool(secret and request.headers.get('X-BunnyStream-Signature-Version') == 'v1'
                and request.headers.get('X-BunnyStream-Signature-Algorithm') == 'hmac-sha256'
                and re.fullmatch('[0-9a-f]{64}', signature)
                and hmac.compare_digest(signature, hmac.digest(secret.encode(), request.body, 'sha256').hex()))


@csrf_exempt
@require_POST
def bunny(request):
    try:
        data = _body(request)
        library = os.environ.get('BUNNY_LIVE_STREAM_LIBRARY_ID', '')
        if (not library or str(data.get('VideoLibraryId')) != library or
                not _signed(request, os.environ.get('BUNNY_LIVE_STREAM_READ_ONLY_KEY'))):
            return HttpResponse(status=403)
        status = data.get('Status')
        if type(status) is not int or status not in (3, 4, 5, 8):
            return HttpResponse(status=204)
        video = str(UUID(str(data.get('VideoGuid'))))
        key = fingerprint(library, video, status, data.get('EventId') or sha256(request.body).hexdigest())
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute("""SELECT id,target_id FROM public.curriculum_video_import
                WHERE target_kind='live_session' AND library_id=%s AND video_id=%s
                  AND status IN ('processing','uploading') LIMIT 2""", [library, video])
            matches = cursor.fetchall()
            if len(matches) == 1:
                asset, series = matches[0]
                _save(cursor, key, series, 'bunny', asset)
        return HttpResponse(status=202)
    except (ValueError, RequestDataTooBig, RecursionError):
        return HttpResponse(status=400)
    except DatabaseError:
        log.warning('Lecture inbox temporarily unavailable for Bunny.')
        return HttpResponse(status=503)
