"""Signed observations shared by ordinary activities and Studio weekly reading."""
import json
from time import perf_counter
from django.db import connections, transaction, OperationalError
from django.http import JsonResponse
from django.utils import timezone
from login.permissions import learner_self_or_admin
from . import timing_ownership as ownership
from .timing_drafts import token_hash


def require_owned(claims):
    if claims.get('ownershipVersion') != 1:
        from .time_tracking import TrackingSessionError
        raise TrackingSessionError('This earlier timing draft is retained for separate review. Refresh the page to start new study timing.',
                                   code='legacy_timing_review_required')


def identity(token, claims):
    return dict(kind=claims['learnerKind'], learner_id=claims['learnerId'],
                session_id=claims['sessionId'], token_hash=token_hash(token),
                page=claims['activityKind'] == 'weekly_reading')


def is_playback_video(claims):
    return claims['activityKind'] == 'video' and claims['countingMode'] == 'active_playback'


def start(session, claims, now):
    with transaction.atomic(using='enrolment'), connections['enrolment'].cursor() as cursor:
        # Preparing an activity (including an unopened mounted view) is not
        # active study. Video preparation allows later playback observations
        # without reserving reading time while the player is paused.
        ownership.reserve(cursor, **identity(session['trackingToken'], claims), now=now,
                          active=claims['activityKind'] == 'weekly_reading', playback=is_playback_video(claims))
    return dict(timingProtocol=1, learnerKind=claims['learnerKind'], learnerId=claims['learnerId'],
                activityKind=claims['activityKind'], activityId=claims['activityId'], elapsedMilliseconds=0,
                **({'playbackPrepared': True} if is_playback_video(claims) else {}))


def evidence(token, claims, started_at, now):
    require_owned(claims)
    with transaction.atomic(using='enrolment'), connections['enrolment'].cursor() as cursor:
        spans = ownership.verified_intervals(cursor, **identity(token, claims), started_at=started_at, now=now)
    return {'ownedSeconds': sum(b-a for a,b in spans)//1000, 'ownedIntervals': spans}


def record(token, claims, started_at, *, intervals, active, now=None, producer=None, end_visit=False):
    require_owned(claims)
    if type(active) is not bool:
        raise ValueError('Supply an active timing state.')
    if type(end_visit) is not bool or (end_visit and claims['activityKind'] != 'weekly_reading'):
        raise ValueError('Invalid visit state.')
    now = now or timezone.now()
    owner = None
    if claims['activityKind'] == 'weekly_reading':
        from .weekly_reading import prepare_checkpoint
        # Authorization is fresh for every request, never a session cache.
        # The expensive authoritative plan read must not hold timing/row locks.
        owner = prepare_checkpoint(claims, now)
        owner['_bridgeEndVisit'] = end_visit
    with transaction.atomic(using='enrolment'), connections['enrolment'].cursor() as cursor, \
            ownership.checkpoint(cursor):
        scope = identity(token, claims)
        playback = is_playback_video(claims)
        ownership.observe(cursor, **scope, started_at=started_at, now=now, intervals=intervals, playback=playback)
        ownership.reserve(cursor, **scope, now=now, active=active and not end_visit, producer=producer, playback=playback)
        spans = ownership.verified_intervals(cursor, **scope, started_at=started_at, now=now)
        result = {'sessionId': claims['sessionId'], 'verifiedSeconds': sum(b-a for a,b in spans)//1000,
                  'elapsedMilliseconds': max(0, int((now-started_at).total_seconds()*1000)),
                  **({'playbackPrepared': True} if playback else {})}
        if scope['page']:
            from .weekly_reading import persist
            result.update(persist(cursor, claims, spans, now, owner=owner))
            result['pausedByActivity'] = ownership.other_activity_active(cursor, kind=scope['kind'], learner_id=scope['learner_id'], now=now)
            result['leaseExpiresElapsedMilliseconds'] = result['elapsedMilliseconds'] + (ownership.LEASE_MS if active and not end_visit else 0)
    return result


@learner_self_or_admin(query_param='learnerId')
def observations(request):
    processing_started = perf_counter()
    if request.method != 'POST':
        return JsonResponse({'error': 'Method not allowed.'}, status=405)
    from .time_tracking import load_tracking_claims, TrackingSessionError, tracking_session_already_used
    from old_otjh.service import ServiceError
    kind, learner = request.GET.get('kind'), request.GET.get('learnerId')
    if kind not in {'commercial', 'apprenticeship'} or not learner:
        return JsonResponse({'error': 'Unknown learner.'}, status=400)
    try:
        payload = json.loads(request.body)
        if not isinstance(payload, dict):
            raise ValueError('Expected an object.')
        token = payload.get('trackingToken')
        claims, started = load_tracking_claims(token, learner_kind=kind, learner_id=learner,
            activity_kind=payload.get('activityKind'), activity_id=payload.get('activityId'), allow_expired=True)
        require_owned(claims)
        if claims['activityKind'] == 'weekly_reading':
            from .weekly_reading import require_reading_account
            require_reading_account(request, int(learner))
        else:
            from .live_session_access import access_refusal
            refused = access_refusal(kind, learner, claims['activityId'])
            if refused is not None:
                return refused
            if tracking_session_already_used(claims['sessionId']):
                raise TrackingSessionError('This activity has already been saved.', code='tracking_session_used')
        producer = payload.get('producer')
        if not isinstance(producer, str) or not 1 <= len(producer) <= 64:
            raise ValueError('A timing client identity is required.')
        result = record(token, claims, started, intervals=payload.get('intervals', []), active=payload.get('active'), producer=producer,
                        end_visit=payload.get('endVisit', False))
        if claims['activityKind'] == 'weekly_reading':
            # A slow transaction consumes part of its lease. Report the actual
            # remaining window, not a fresh 90 seconds at response arrival.
            result['elapsedMilliseconds'] = max(0, int((timezone.now()-started).total_seconds()*1000))
            result['leaseRemainingMilliseconds'] = max(0, result['leaseExpiresElapsedMilliseconds']-result['elapsedMilliseconds'])
            result['serverProcessingMilliseconds'] = int((perf_counter()-processing_started)*1000)
        response = JsonResponse(result)
        response['Cache-Control'] = 'private, no-store'
        return response
    except ServiceError as exc:
        details = {}
        if getattr(exc, 'reporting_month', None):
            details = {'reportingMonth': exc.reporting_month, 'recordingMonth': exc.recording_month}
        return JsonResponse({'error': str(exc), 'code': exc.code, **details}, status=exc.status)
    except TrackingSessionError as exc:
        return JsonResponse({'error': str(exc), 'code': exc.code}, status=409)
    except OperationalError as exc:
        if getattr(exc.__cause__, 'sqlstate', None) != '55P03':
            raise
        return JsonResponse({'error': 'Another save is in progress. Your intervals are kept; retry shortly.',
                             'code': 'timing_busy'}, status=409)
    except (ValueError, UnicodeDecodeError) as exc:
        return JsonResponse({'error': str(exc)}, status=400)
