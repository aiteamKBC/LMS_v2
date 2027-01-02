"""Server-issued timing sessions for learner activities.

The browser measures active time because it can observe playback/visibility.
A signed server session and learner-wide owned intervals bound verifiedSeconds.
New automatic timers save this verified duration. Explicit manual input and
historical saved credits retain their existing independent business rules.
"""
import json
import math
import uuid

from django.core import signing
from django.http import JsonResponse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.csrf import csrf_exempt

from login.permissions import learner_self_or_admin
from .working_hours_holidays import is_working_hours_holiday
from config.working_hours import UK, WORKING_DAY_START, WORKING_DAY_END, WORKING_WEEKDAYS


TRACKING_SALT = "learner-api.activity-time.v1"
TRACKING_MAX_AGE_SECONDS = 24 * 60 * 60
ACTIVITY_KINDS = {"quiz", "video", "component", "weekly_reading"}
COUNTING_MODES = {"active_quiz", "active_playback", "visible_page"}
ALLOWED_MODES_BY_KIND = {
    "weekly_reading": {"visible_page"},
    "quiz": {"active_quiz"},
    "video": {"active_playback", "visible_page"},
    "component": {"visible_page", "active_playback"},
}


class TrackingSessionError(ValueError):
    """The timing token is absent, invalid, expired, or mismatched."""

    def __init__(self, message, *, code='invalid_tracking_session'):
        super().__init__(message)
        self.code = code


def component_access_is_open(at=None):
    """Learning components are available 24/7."""
    return True


def outside_uk_working_hours(at=None, *, component_id=None, quiz_id=None):
    """Outside UK weekday 08:00-17:00 or a selected GOV.UK bank holiday.

    Europe/London applies GMT/BST automatically. Components remain available.

    No longer the completion gate: a Finish click is judged by
    ``working_rules.working_rule_failure``, which scopes holidays to the
    learner's own cohort and names the reason. Kept as the unscoped predicate
    for callers that only need the coarse question.
    """
    instant = at or timezone.now()
    if timezone.is_naive(instant):
        instant = timezone.make_aware(instant, UK)
    local = instant.astimezone(UK)
    return (local.weekday() not in WORKING_WEEKDAYS or not (WORKING_DAY_START <= local.time() < WORKING_DAY_END)
            or is_working_hours_holiday(local.date(), component_id=component_id, quiz_id=quiz_id))


def enforce_component_access_window(at=None):
    # Kept as a compatibility seam for the signed tracking flow. Access is
    # currently unrestricted, so starting and submitting are always allowed.
    return None


def _error(message, status):
    return JsonResponse({"error": message}, status=status)


def _normalise_claimed_seconds(value):
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        raise TrackingSessionError("timeTakenSeconds must be a non-negative number.") from None
    if not math.isfinite(seconds) or seconds < 0:
        raise TrackingSessionError("timeTakenSeconds must be a non-negative number.")
    return int(seconds)


def selected_duration(tracking, source):
    """Manual selections remain explicit; new timers use owned evidence only."""
    if source == 'input' or (source == 'timer' and not tracking['source'].startswith('signed_session_owned_')):
        return tracking['claimedSeconds']
    return tracking['verifiedSeconds']


def issue_tracking_session(*, activity_kind, activity_id, learner_kind, learner_id, counting_mode, issued_at=None, persistent=False, ownership=False, context=None):
    if activity_kind not in ACTIVITY_KINDS:
        raise TrackingSessionError("Unknown activity kind.")
    if not str(activity_id).strip():
        raise TrackingSessionError("activityId is required.")
    if counting_mode not in ALLOWED_MODES_BY_KIND[activity_kind]:
        raise TrackingSessionError("The time-counting mode is not valid for this activity kind.")

    started_at = issued_at or timezone.now()
    enforce_component_access_window(started_at)
    claims = {
        "sessionId": str(uuid.uuid4()),
        "activityKind": activity_kind,
        "activityId": str(activity_id),
        "learnerKind": learner_kind,
        "learnerId": str(learner_id),
        "countingMode": counting_mode,
        "startedAt": started_at.isoformat(),
    }
    if persistent:
        claims['persistent'] = True
    if ownership:
        claims['ownershipVersion'] = 1
        if context is not None:
            claims['context'] = context
    session = {
        "trackingToken": signing.dumps(claims, salt=TRACKING_SALT, compress=True),
        "startedAt": claims["startedAt"],
        "sessionId": claims["sessionId"],
        "countingMode": counting_mode,
    }
    from contextlib import nullcontext
    from django.db import transaction
    # A busy ownership acquisition must not leave an inaccessible signed draft.
    # Legacy clients retain their existing checkpoint transaction boundary.
    with transaction.atomic(using='enrolment') if ownership else nullcontext():
        if persistent:
            from .timing_drafts import checkpoint
            session.update(checkpoint(session['trackingToken'], activity_kind=activity_kind, activity_id=activity_id,
                learner_kind=learner_kind, learner_id=learner_id, seconds=0))
        if ownership:
            from .owned_timing import start
            session.update(start(session, claims, started_at))
    return session


def tracking_session_already_used(session_id):
    """The partial unique index is the race-safe guard; this gives a clear 409."""
    from .models import LearnerProgressEntry

    return LearnerProgressEntry.objects.using("enrolment").filter(
        time_tracking_session_ref=str(session_id or "")
    ).exists()


def load_tracking_claims(token, *, activity_kind, activity_id, learner_kind, learner_id, allow_expired=False):
    if not isinstance(token, str) or not token:
        raise TrackingSessionError("A server-issued trackingToken is required. Reopen the activity and try again.")
    try:
        claims = signing.loads(token, salt=TRACKING_SALT)
    except signing.SignatureExpired:
        raise TrackingSessionError("The activity timing session has expired. Your answers and timing draft are kept.", code='expired_tracking_session') from None
    except signing.BadSignature:
        raise TrackingSessionError("The activity timing session is invalid. Your answers and timing draft are kept.", code='invalid_tracking_signature') from None

    if not isinstance(claims, dict) or not isinstance(claims.get('sessionId'), str) or not claims['sessionId']:
        raise TrackingSessionError('The activity timing session is invalid.')
    expected = {
        "activityKind": activity_kind,
        "activityId": str(activity_id),
        "learnerKind": learner_kind,
        "learnerId": str(learner_id),
    }
    if any(str(claims.get(key, "")) != str(value) for key, value in expected.items()):
        raise TrackingSessionError("The activity timing session does not match this learner or activity.", code='tracking_identity_mismatch')

    counting_mode = str(claims.get("countingMode") or "")
    if counting_mode not in COUNTING_MODES:
        raise TrackingSessionError("The activity timing session has an invalid counting mode.")
    started_at = parse_datetime(str(claims.get("startedAt") or ""))
    if started_at is None or timezone.is_naive(started_at):
        raise TrackingSessionError("The activity timing session has an invalid start time.")
    if not allow_expired and not claims.get('persistent'):
        try:
            signing.loads(token, salt=TRACKING_SALT, max_age=TRACKING_MAX_AGE_SECONDS)
        except signing.SignatureExpired:
            # Only an authenticated checkpoint can adopt an expired legacy
            # session. Ordinary completion never creates/renews a lease.
            from .timing_drafts import read_evidence
            read_evidence(token, claims, started_at, timezone.now())
    return claims, started_at


def verify_tracking_session(token, *, activity_kind, activity_id, learner_kind, learner_id,
                            claimed_seconds, submitted_at=None):
    claims, started_at = load_tracking_claims(token, activity_kind=activity_kind, activity_id=activity_id,
        learner_kind=learner_kind, learner_id=learner_id)
    counting_mode = claims['countingMode']
    if learner_kind in {'commercial', 'apprenticeship'}:
        from .owned_timing import require_owned
        require_owned(claims)

    submitted_at = submitted_at or timezone.now()
    enforce_component_access_window(submitted_at)
    server_session_seconds = max(0, int((submitted_at - started_at).total_seconds()))
    evidence = {}
    if claims.get('persistent'):
        from .timing_drafts import read_evidence
        evidence = read_evidence(token, claims, started_at, timezone.now())
    else:
        try:
            signing.loads(token, salt=TRACKING_SALT, max_age=TRACKING_MAX_AGE_SECONDS)
        except signing.SignatureExpired:
            from .timing_drafts import read_evidence
            evidence = read_evidence(token, claims, started_at, timezone.now())
    if evidence:
        from .timing_drafts import evidence_budget, elapsed_ms
        server_session_seconds = evidence_budget(evidence['trackingWindows'], elapsed_ms(started_at, submitted_at))
    claimed = _normalise_claimed_seconds(claimed_seconds)
    verified = min(claimed, server_session_seconds)
    if claims.get('ownershipVersion') == 1:
        from .owned_timing import evidence as owned_evidence
        evidence.update(owned_evidence(token, claims, started_at, submitted_at))
        verified = min(verified, evidence['ownedSeconds'])
    return {
        "sessionId": str(claims.get("sessionId") or ""),
        "startedAt": started_at,
        "submittedAt": submitted_at,
        "claimedSeconds": claimed,
        "verifiedSeconds": verified,
        "countingMode": counting_mode,
        "source": f"signed_session_{'owned' if claims.get('ownershipVersion') == 1 else 'capped'}_{counting_mode}",
        "calculation": ("min(client_active_seconds, signed_server_session_seconds, learner_owned_seconds)"
                        if claims.get('ownershipVersion') == 1 else "min(client_active_seconds, signed_server_session_seconds)"),
        **evidence,
        # A declared completion instant can be earlier than the current lease.
        "serverSessionSeconds": server_session_seconds,
    }


@csrf_exempt
@learner_self_or_admin(query_param="learnerId")
def start_time_tracking(request):
    if request.method != "POST":
        return _error("Method not allowed.", 405)

    learner_kind = (request.GET.get("kind") or "").strip()
    learner_id = (request.GET.get("learnerId") or "").strip()
    if learner_kind not in {"commercial", "apprenticeship"} or not learner_id:
        return _error("kind and learnerId query params are required.", 400)
    try:
        payload = json.loads(request.body.decode("utf-8")) if request.body else {}
    except (ValueError, UnicodeDecodeError) as exc:
        return _error(f"Invalid JSON body: {exc}", 400)
    if not isinstance(payload, dict) or payload.get('timingProtocol') != 1:
        return JsonResponse({'error': 'Please refresh this page before starting study timing.', 'code': 'timing_client_refresh_required'}, status=409)
    if payload.get('activityKind') == 'weekly_reading':
        return _error('Start weekly reading from the assigned Studio week.', 400)

    from .live_session_access import access_refusal
    refused = access_refusal(learner_kind, learner_id, payload.get('activityId'))
    if refused is not None:
        return refused
    try:
        session = issue_tracking_session(
            activity_kind=str(payload.get("activityKind") or "").strip(),
            activity_id=str(payload.get("activityId") or "").strip(),
            learner_kind=learner_kind,
            learner_id=learner_id,
            counting_mode=str(payload.get("countingMode") or "").strip(),
            persistent=payload.get('persistent') is True,
            ownership=True,
        )
    except TrackingSessionError as exc:
        if exc.code == 'timing_busy':
            return JsonResponse({'error': str(exc), 'code': exc.code}, status=409)
        return _error(str(exc), 400)
    from django.conf import settings
    from django.middleware.csrf import get_token
    session['csrfToken'] = get_token(request)
    session['rewardTracking'] = False
    if getattr(settings, 'KBC_SHARED_REWARDS_READY', False) is True:
        from .reward_tracking import capability
        from .mobile import MobileError
        try:
            session['rewardTracking'] = capability(request, str(payload.get('activityKind') or ''), str(payload.get('activityId') or ''))
        except MobileError:
            session['rewardTracking'] = False
    return JsonResponse(session)


@csrf_exempt
@learner_self_or_admin(query_param="learnerId")
def checkpoint_time_tracking(request):
    if request.method != 'POST':
        return _error('Method not allowed.', 405)
    kind = (request.GET.get('kind') or '').strip()
    learner_id = (request.GET.get('learnerId') or '').strip()
    if kind not in {'commercial', 'apprenticeship'} or not learner_id:
        return _error('kind and learnerId query params are required.', 400)
    try:
        payload = json.loads(request.body)
        if not isinstance(payload, dict):
            raise ValueError('Expected an object.')
        from .live_session_access import access_refusal
        refused = access_refusal(kind, learner_id, payload.get('activityId'))
        if refused is not None:
            return refused
        from .timing_drafts import checkpoint
        claims, _ = load_tracking_claims(payload.get('trackingToken'), activity_kind=payload.get('activityKind'),
            activity_id=payload.get('activityId'), learner_kind=kind, learner_id=learner_id, allow_expired=True)
        from .owned_timing import require_owned
        require_owned(claims)
        result = checkpoint(payload.get('trackingToken'), activity_kind=payload.get('activityKind'),
            activity_id=payload.get('activityId'), learner_kind=kind, learner_id=learner_id,
            seconds=payload.get('elapsedSeconds', 0))
        from django.middleware.csrf import get_token
        result['csrfToken'] = get_token(request)
    except TrackingSessionError as exc:
        return JsonResponse({'error': str(exc), 'code': exc.code}, status=409 if exc.code in {'tracking_session_used', 'legacy_timing_review_required'} else 400)
    except (ValueError, UnicodeDecodeError):
        return _error('Invalid timing request.', 400)
    response = JsonResponse(result)
    response['Cache-Control'] = 'private, no-store'
    return response
