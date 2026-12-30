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
from coach_api import graph_delivery, graph_wakeup
from config.observability import metric_event

log = logging.getLogger("curriculum_api.lecture_notifications")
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
    if series.startswith(('review:', 'coach:')):
        cursor.execute("""INSERT INTO "Coach".review_events(event_key,binding)
            VALUES (%s,%s) ON CONFLICT DO NOTHING""", [key, series])
        if cursor.rowcount:
            graph_wakeup.notify('coach')
        created = bool(cursor.rowcount)
        if kind == 'lifecycle':
            if series.startswith('coach:'):
                cursor.execute("""UPDATE "Feedback".coach_occurrence SET refresh_at=now() WHERE binding=%s""", [series])
            cursor.execute("""UPDATE "Coach".review_watch SET next_check=now() WHERE binding=%s""", [series])
            cursor.execute("""UPDATE "Coach".review_automation SET next_scan=now() WHERE singleton""")
        return created
    cursor.execute("""INSERT INTO "Feedback".lecture_events(event_key,series_id,kind,asset_id)
        VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING""", [key, series, kind, asset])
    if cursor.rowcount:
        graph_wakeup.notify('session')
    return bool(cursor.rowcount)


def _reject(reason):
    metric_event('graph_notification', outcome='rejected', reason=reason)
    return False


def _receive_graph(cursor, item, tenant, authenticated=False):
    if not isinstance(item, dict) or not tenant or item.get('tenantId') != tenant:
        return _reject('tenant')
    state = item.get('clientState')
    if not isinstance(state, str) or not 1 <= len(state) <= 128:
        return _reject('missing_state')
    try:
        sid = UUID(str(item.get('subscriptionId')))
    except ValueError:
        return _reject('invalid_subscription')
    cursor.execute("""SELECT s.series_id,s.kind,s.state_hash,r.graph_on,
        s.expires_at>now()-interval '4 hours' FROM "Feedback".lecture_subscriptions s
        JOIN "Feedback".lecture_runtime r ON r.singleton WHERE s.subscription_id=%s""", [sid])
    row = cursor.fetchone()
    if not row and (graph_delivery.calls_enabled() or graph_delivery.calendars_enabled()):
        cursor.execute("""SELECT s.binding,s.kind,s.state_hash,r.graph_on,s.expires_at>now()
            FROM "Feedback".graph_watches s JOIN "Feedback".lecture_runtime r ON r.singleton
            WHERE s.subscription_id=%s""", [sid])
        row = cursor.fetchone()
    if not row:
        from coach_api.calendar_notification_pilot import receive
        return receive(cursor, sid, fingerprint(state), item, reject=_reject)
    series, kind, expected, lecture_on, current = row
    if not hmac.compare_digest(expected, fingerprint(state)):
        return _reject('state_mismatch')
    if not current:
        return _reject('expired_subscription')
    if ((kind == 'calls' and not graph_delivery.calls_enabled())
            or (kind == 'calendar' and not graph_delivery.calendars_enabled())):
        return _reject('watch_disabled')
    if series.startswith('coach:') and not (graph_delivery.enabled() and graph_delivery.calendars_enabled()):
        return _reject('watch_disabled')
    if kind == 'calendar' or series.startswith(('review:', 'coach:')):
        cursor.execute('SELECT graph_on,origin FROM "Coach".review_automation WHERE singleton')
        flags = cursor.fetchone()
        if not flags or not flags[0]:
            return _reject('review_disabled')
        if (kind in ('calendar', 'calls') or series.startswith('coach:')) and (not flags[1] or flags[1] != os.environ.get('FRONTEND_URL', '').rstrip('/')):
            return _reject('origin_mismatch')
    elif not lecture_on:
        return _reject('lecture_disabled')
    lifecycle = item.get('lifecycleEvent')
    if lifecycle:
        if lifecycle not in ('subscriptionRemoved', 'reauthorizationRequired', 'missed'):
            return _reject('unsupported_lifecycle')
        metric_event('graph_watch_alarm', stage=kind, reason=lifecycle)
        if kind in ('calls', 'calendar'):
            from curriculum_api import graph_watches
            graph_watches.lifecycle(cursor, sid, series, kind, lifecycle)
            if kind == 'calendar':
                return graph_watches.calendar_hint(cursor, series, item)
        else:
            if lifecycle == 'subscriptionRemoved':
                cursor.execute('DELETE FROM "Feedback".lecture_subscriptions WHERE subscription_id=%s', [sid])
            else:
                cursor.execute('UPDATE "Feedback".lecture_subscriptions SET renew_at=now() WHERE subscription_id=%s', [sid])
            if not series.startswith(('review:', 'coach:')):
                cursor.execute('UPDATE "Feedback".lecture_runtime SET next_renewal=now() WHERE singleton')
        _save(cursor, fingerprint(str(sid), lifecycle, item.get('subscriptionExpirationDateTime')), series, 'lifecycle')
        return True
    if kind == 'calendar':
        from curriculum_api.graph_watches import calendar_hint
        return calendar_hint(cursor, series, item) or _reject('calendar_payload')
    if kind == 'calls':
        from curriculum_api.graph_rich import call_event
        if not authenticated or item.get('changeType') != 'updated':
            return _reject('publisher')
        event = call_event(item.get('encryptedContent'))
        if not event:
            return _reject('call_payload')
        if event[0] == 'callEnded':
            key = fingerprint(series, *event)
            created = _save(cursor, key, series, 'graph')
            stage = 'review' if series.startswith('review:') else 'coach' if series.startswith('coach:') else 'lecture'
            transaction.on_commit(lambda: metric_event(
                'graph_notification', outcome='verified' if created else 'duplicate',
                reason='call_ended', stage=stage, matched_id=key[:16]))
        return True
    resource = item.get('resource')
    if item.get('changeType') != 'created' or not isinstance(resource, str) or not resource:
        return _reject('artifact_payload')
    # Only the stored binding selects a job, never a callback URL.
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
        body = _body(request)
        items = body.get('value')
        if not isinstance(items, list) or not 1 <= len(items) <= 100:
            return HttpResponse(status=400)
        from coach_api.views import get_graph_settings
        settings = get_graph_settings()
        tenant = settings['tenant_id']
        authenticated = False
        if graph_delivery.calls_enabled() and any(isinstance(i, dict) and 'encryptedContent' in i for i in items):
            from curriculum_api.graph_rich import verified
            authenticated = verified(body.get('validationTokens'), tenant, settings.get('client_id'))
        # Exact copies within one delivery require only one binding check.
        # Persistent keys still handle reordered objects and later replays.
        unique = {fingerprint(item): item for item in items}
        with transaction.atomic(), connection.cursor() as cursor, graph_wakeup.batch():
            valid = sum(_receive_graph(cursor, item, tenant, authenticated) for item in unique.values())
        return HttpResponse(status=202 if valid else 403)
    except (ValueError, RequestDataTooBig, RecursionError):
        return HttpResponse(status=400)
    except (DatabaseError, graph_delivery.KeysUnavailable):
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
