"""Bounded subscriptions for visible rows. PostgreSQL events, never polling.

LISTEN precedes the first read. Durable invalidation makes opening a page
recover its selected IDs even when changes happened without a connected viewer.
"""
import asyncio
from contextlib import suppress
import json
import logging

from asgiref.sync import sync_to_async
from django.core.handlers.asgi import ASGIRequest
from django.db import connections
from django.db.models.functions import Lower, Trim
from django.http import JsonResponse, StreamingHttpResponse
from django.utils import timezone
from django.views.decorators.http import require_GET
import psycopg

from coach_api.auth import authenticated_coach_email, coach_access_required
from coach_api.dashboard.infrastructure import activity_plan_snapshots as snapshots
from learner_api.models import LearnerProfile

CHANNEL = 'lms_coach_activity_changed'
MAX_IDS = 25
log = logging.getLogger("coach_api.activity_plan_stream")


def selected_ids(raw):
    values = raw.split(',')
    if not 1 <= len(values) <= MAX_IDS or any(
        not v.isascii() or not v.isdecimal() or len(v) > 19 or not 0 < int(v) < 2**63 for v in values
    ):
        raise ValueError('Supply up to 25 learner IDs.')
    return sorted(set(map(int, values)))


def notification(payload, selected):
    value = json.loads(payload)
    ids = value.get('ids') if isinstance(value, dict) else None
    if (not isinstance(value, dict) or value.get('kind') not in ('source', 'snapshot') or not isinstance(ids, list)
            or not 1 <= len(ids) <= 100 or any(type(pk) is not int or not 0 < pk < 2**63 for pk in ids)):
        raise ValueError('Invalid activity event')
    return value['kind'], set(ids) & set(selected)


@coach_access_required
def owned_ids(request, ids):
    owner = authenticated_coach_email(request)
    return dict(LearnerProfile.objects.using(snapshots.ALIAS).annotate(owner=Lower(Trim('coach_email')))
        .filter(pk__in=ids, owner=owner, enrolment_id__isnull=False).values_list('pk', 'enrolment_id'))


def read_selected(request, ids, *, prepare):
    # Reauthorize on actual events; a long stream must not retain a revoked
    # account/role or a learner who has moved to a different coach.
    for name in ('login_account', 'login_session'):
        request.__dict__.pop(name, None)
    try:
        owned = owned_ids(request, ids)
        if not isinstance(owned, dict):
            raise PermissionError('Stream authorization ended')
        rows = {int(row.scope_id): row for row in snapshots.store().filter(scope_id__in=list(map(str, owned)))}
        results, pending, invalidate = [], [], []
        now = timezone.now()
        for pk in ids:
            if pk not in owned:
                results.append({'learnerId': str(pk), 'removed': True})
                continue
            row = rows.get(pk)
            fields = snapshots.snapshot_fields(row, owned[pk], now=now)
            if prepare and fields['activityPlanState'] != 'ready':
                pending.append(pk)
                if row and (row.expires_at is None or row.expires_at > now):
                    invalidate.append(pk)
                fields['activityPlanState'] = 'updating' if fields['activityPlan'] else 'pending'
            results.append({'learnerId': str(pk), **fields})
        if pending:
            snapshots.ensure_profiles(pending)
            # Source triggers already set the dirty revision. A second viewer
            # must not change it while the first viewer's build is in flight.
            if invalidate:
                from django.db.models import Q
                snapshots.store().filter(scope_id__in=list(map(str, invalidate))).filter(
                    Q(expires_at__isnull=True) | Q(expires_at__gt=now)).update(expires_at=now)
            snapshots.request_refresh(pending)
        return results
    finally:
        connections.close_all()


def connection_parameters():
    db = connections[snapshots.ALIAS]
    if db.vendor != 'postgresql':
        raise RuntimeError('Activity events require PostgreSQL')
    params = db.get_connection_params().copy()
    params.pop('cursor_factory', None)  # Django supplies a synchronous cursor.
    host = str(params.get('host') or '')
    if host.endswith('.neon.tech'):
        params['host'] = host.replace('-pooler.', '.')
    # A session connection is essential: transaction poolers cannot LISTEN.
    params.update(autocommit=True, connect_timeout=10, application_name='coach_activity_stream')
    with db.cursor() as cursor:
        cursor.execute("SELECT current_database(),current_setting('neon.branch_id',true),to_regprocedure('\"Learner\".invalidate_coach_activity(bigint[])') IS NOT NULL")
        database, branch, installed = cursor.fetchone()
    db.close()
    if not installed:
        raise RuntimeError('Apply the activity event migration before opening streams')
    return params, (database, branch)


def frame(event, value):
    return f'event: {event}\ndata: {json.dumps(value, separators=(",", ":"))}\n\n'


async def stream(request, ids, params, identity):
    pending_source, pending_snapshot = set(), set()
    wake = asyncio.Event()
    listener = None
    failure = []
    try:
        async with await psycopg.AsyncConnection.connect(**params) as conn:
            cursor = await conn.execute("SELECT current_database(),current_setting('neon.branch_id',true)")
            if tuple(await cursor.fetchone()) != identity:
                raise RuntimeError('Notification database differs from application database')
            await conn.execute(f'LISTEN {CHANNEL}')

            async def receive():
                try:
                    async for event in conn.notifies():
                        try:
                            kind, affected = notification(event.payload, ids)
                        except (ValueError, TypeError):
                            continue
                        if affected:
                            (pending_source if kind == 'source' else pending_snapshot).update(affected)
                            wake.set()
                except Exception:
                    failure.append(True)
                    wake.set()

            listener = asyncio.create_task(receive())
            yield frame('plans', await sync_to_async(read_selected)(request, ids, prepare=True))
            while True:
                try:
                    await asyncio.wait_for(wake.wait(), timeout=20)
                except asyncio.TimeoutError:
                    # Transport keepalive only: no database/API request.
                    yield ': keepalive\n\n'
                    continue
                wake.clear()
                if failure:
                    raise RuntimeError('Activity notification connection ended')
                changed, ready = sorted(pending_source), sorted(pending_snapshot - pending_source)
                pending_source.clear()
                pending_snapshot.clear()
                for selected, prepare in ((changed, True), (ready, False)):
                    if selected:
                        yield frame('plans', await sync_to_async(read_selected)(request, selected, prepare=prepare))
    except asyncio.CancelledError:
        raise
    except Exception as error:
        log.warning('activity_plan_stream_ended error=%s', type(error).__name__)
        yield frame('unavailable', {'message': 'Live activity updates disconnected.'})
    finally:
        if listener is not None:
            listener.cancel()
            with suppress(asyncio.CancelledError):
                await listener


@coach_access_required
@require_GET
def activity_plan_stream(request):
    try:
        ids = selected_ids(request.GET.get('learnerIds', ''))
    except ValueError as error:
        return JsonResponse({'error': str(error)}, status=400)
    if not isinstance(request, ASGIRequest):
        return JsonResponse({'error': 'Live activity updates require the ASGI server.'}, status=503)
    owned = owned_ids(request, ids)
    if not isinstance(owned, dict):
        return owned
    if set(owned) != set(ids):
        return JsonResponse({'error': 'Learner not found.'}, status=404)
    try:
        params, identity = connection_parameters()
    except Exception:
        return JsonResponse({'error': 'Live activity updates unavailable.'}, status=503)
    response = StreamingHttpResponse(stream(request, ids, params, identity), content_type='text/event-stream')
    response['Cache-Control'] = 'private, no-cache, no-store, no-transform'
    # GZipMiddleware buffers small frames until its compressor fills. This
    # event channel must deliver each update/keepalive as soon as it is yielded.
    response['Content-Encoding'] = 'identity'
    response['X-Accel-Buffering'] = 'no'
    return response
