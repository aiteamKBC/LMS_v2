"""Authorize Studio visit timing and credit its new required activity."""
import json
from datetime import datetime, timezone as utc
from zoneinfo import ZoneInfo
from django.db import connections
from django.http import JsonResponse
from django.middleware.csrf import get_token
from login.permissions import learner_self_only
from old_otjh.service import ServiceError

KIND = 'weekly_page_reading'
SOURCE = 'studio_weekly_reading'
UK = ZoneInfo('Europe/London')


def recording_month(at):
    """Current study boundary, independent of curriculum and existing credits."""
    local = at.astimezone(UK)
    return {'recordingMonth': local.strftime('%Y-%m'),
            'recordingMonthStartedAt': local.replace(day=1, hour=0, minute=0, second=0, microsecond=0).isoformat()}


def require_reading_account(request, learner_id):
    account = getattr(request, 'login_account', None)
    if not account or account.role != 'learner' or int(account.subject_id) != learner_id:
        raise ServiceError('Reading time is available only in your own learner view.', 'read_only', 403)


def scope(request, kind, learner_id, ref, *, visit=False):
    from .dashboard_weekly import read_dashboard_weekly, SOURCE_MODELS, WEEKLY_SOURCE_FIELDS
    from .identity import learner_profile_for_source
    from .weekly_certificate import parse_week_ref
    require_reading_account(request, learner_id)
    from .programme_access import learning_access

    module_id, week_id = parse_week_ref(ref)
    model = SOURCE_MODELS.get(kind)
    if model is None:
        raise ServiceError('Unknown learner.', 'not_found', 404)
    source = model.all_learners.only(*WEEKLY_SOURCE_FIELDS).filter(pk=learner_id).first()
    if source is None or source.learner_type != kind:
        raise ServiceError('Unknown learner.', 'not_found', 404)
    if learning_access(source)['blocked']:
        raise ServiceError('Study timing opens when your programme starts.', 'programme_not_started', 403)
    if learner_profile_for_source(source, learner_id, active_only=True, heal=False) is None:
        raise ServiceError('Your learner profile must be active.', 'learner_profile_inactive', 409)
    payload = read_dashboard_weekly(source, learner_id, module_id=module_id, physical_week_id=week_id,
        include_actions=False, module_navigation=True, prefer_current=False, home_projection=True)
    week = next((w for w in payload['weeks'] if str(w.get('weekId')) == week_id and str(w['moduleId']) == module_id), None)
    if not week or not payload.get('selectedWeek') or payload['selectedWeek']['weekId'] != week['id']:
        raise ServiceError('Week not found in your plan.', 'not_found', 404)
    module = next(m for m in payload['modules'] if str(m['id']) == module_id)
    result = {'moduleId': module_id, 'weekId': week_id, 'title': 'Reading of ' + week['title'], 'moduleTitle': module['title']}
    if visit:
        from .weekly_reading_policy import completed_required_activities
        result.update(bridgePolicy=4, completedAtEntry=sorted(completed_required_activities(payload)))
    return result


def require_checkpoint_scope(cursor, claims, owner):
    """Recheck the signed week's current assignment using the authoritative plan.

    Session creation resolves the displayed calendar/title once. A heartbeat
    still checks current identity, lifecycle and normalized plan membership;
    the signed context is never permission to keep studying a removed week.
    """
    from .weekly_certificate import parse_week_ref
    module_id, week_id = parse_week_ref(claims['activityId'])
    if (claims['context']['moduleId'], claims['context']['weekId']) != (module_id, week_id):
        raise ServiceError('Reading identity needs review.', 'identity_review_required', 409)
    from .studio_scope import assigned_week
    cursor.execute('SELECT lifecycle_status,learner_type,enrolment_id FROM "Learner".learners WHERE id=%s', [owner['id']])
    row = cursor.fetchone()
    if not row or row[1] != claims['learnerKind'] or row[2] != int(claims['learnerId']):
        raise ServiceError('Learner identity changed.', 'identity_review_required', 409)
    if row[0] != 'active':
        raise ServiceError('Your learner profile must be active.', 'learner_profile_inactive', 409)
    payload = assigned_week(claims['learnerKind'], int(claims['learnerId']), module_id, week_id)
    selected = payload.get('selectedWeek') or {}
    if not any(str(week.get('weekId')) == week_id and str(week.get('moduleId')) == module_id
               and week.get('id') == selected.get('weekId') for week in payload.get('weeks', [])):
        raise ServiceError('Week not found in your plan.', 'not_found', 404)
    return payload



def monthly_intervals(spans):
    """Split observed instants at London month boundaries, retaining milliseconds."""
    result = {}
    for start, end in spans:
        while start < end:
            local = datetime.fromtimestamp(start/1000, utc.utc).astimezone(UK)
            year, month = local.year + (local.month == 12), local.month % 12 + 1
            boundary = int(datetime(year, month, 1, tzinfo=UK).timestamp()*1000)
            stop = min(end, boundary)
            result.setdefault(local.strftime('%Y-%m'), []).append([start, stop])
            start = stop
    return result


def prepare_checkpoint(claims, now=None):
    """Fresh full assignment authorization before acquiring timing ownership."""
    from . import canonical_learning as canonical
    if claims.get('context', {}).get('bridgePolicy') != 4:
        raise ServiceError('Refresh this week to start visit-based bridge timing. Earlier evidence is retained.',
                           'legacy_timing_review_required', 409)
    owner = canonical.require_profile(int(claims['learnerId']))
    if owner['learner_type'] != claims['learnerKind']:
        raise ServiceError('Learner identity changed.', 'identity_review_required', 409)
    with connections['enrolment'].cursor() as cursor:
        payload = require_checkpoint_scope(cursor, claims, owner)
    from django.utils import timezone
    from .weekly_reading_policy import completed_required_activities, require_recording_date
    require_recording_date(claims['context'], now or timezone.now())
    completed = completed_required_activities(payload)
    return {**owner, '_bridgeActivities': completed,
            '_bridgeNewCompleted': sorted(set(completed) - set(claims['context'].get('completedAtEntry', [])))}


def persist(cursor, claims, spans, now, *, owner=None):
    owner = owner if owner is not None else prepare_checkpoint(claims, now)
    if owner['learner_type'] != claims['learnerKind']:
        raise ServiceError('Learner identity changed.', 'identity_review_required', 409)
    # Monthly signing takes the Created_users lock. Share it before taking
    # the canonical entry-order lock, so signing cannot race this new credit.
    # NOWAIT rolls this entire checkpoint back rather than holding ownership
    # behind another long-running writer. The client retains its intervals.
    cursor.execute('SELECT id FROM enrolment."Created_users" WHERE id=%s FOR UPDATE NOWAIT',
                   [int(claims['learnerId'])])
    if cursor.fetchone() is None:
        raise ServiceError('Learner profile unavailable.', 'not_found', 404)
    cursor.execute('SELECT lifecycle_status,learner_type,enrolment_id FROM "Learner".learners WHERE id=%s FOR UPDATE NOWAIT', [owner['id']])
    identity = cursor.fetchone()
    if not identity or identity != ('active', claims['learnerKind'], int(claims['learnerId'])):
        raise ServiceError('Learner identity changed.', 'identity_review_required', 409)
    from .weekly_bridge import persist as persist_bridge
    return persist_bridge(cursor, claims, spans, now, owner)


@learner_self_only(kwarg='pk')
def start(request, kind, pk):
    from .time_tracking import TrackingSessionError
    from django.utils import timezone
    from .weekly_reading_policy import date_status
    if request.method == 'GET':
        try:
            details = {}
            if request.GET.get('activityId'):
                context = scope(request, kind, pk, request.GET['activityId'])
                details = date_status(context, timezone.now())
            response = JsonResponse({'csrfToken': get_token(request), **recording_month(timezone.now()), **details})
        except ServiceError as exc:
            return JsonResponse({'error': str(exc), 'code': exc.code}, status=exc.status)
        except (ValueError, TypeError):
            return JsonResponse({'error': 'Invalid assigned week.'}, status=400)
        response['Cache-Control'] = 'private, no-store'
        return response
    if request.method != 'POST':
        return JsonResponse({'error': 'Method not allowed.'}, status=405)
    try:
        payload = json.loads(request.body)
        if not isinstance(payload, dict) or payload.get('timingProtocol') != 1:
            return JsonResponse({'error': 'Please refresh this page before starting study timing.', 'code': 'timing_client_refresh_required'}, status=409)
        ref = payload.get('activityId')
        context = scope(request, kind, pk, ref, visit=True)
        status = date_status(context, timezone.now(), payload.get('declaredCompletedAt'))
        if status['dateRequired']:
            return JsonResponse({'error': status['validation']['message'] + ' Change the recording date or page time will not be counted.',
                                 'code': 'reading_date_required', **status}, status=409)
        context.update(recordingDay=status['recordingDay'], declaredAt=status['declaredAt'])
        from .time_tracking import issue_tracking_session
        session = issue_tracking_session(activity_kind='weekly_reading', activity_id=ref, learner_kind=kind,
            learner_id=pk, counting_mode='visible_page', persistent=True, ownership=True, context=context)
        session['csrfToken'] = get_token(request)
        session.update(readingDay=status['recordingDay'], readingPolicy=4, readingDeclaredAt=status['declaredAt'])
        return JsonResponse(session)
    except ServiceError as exc:
        return JsonResponse({'error': str(exc), 'code': exc.code}, status=exc.status)
    except TrackingSessionError as exc:
        if exc.code == 'timing_busy':
            return JsonResponse({'error': str(exc), 'code': exc.code}, status=409)
        return JsonResponse({'error': 'Invalid assigned week.'}, status=400)
    except (ValueError, TypeError):
        return JsonResponse({'error': 'Invalid assigned week.'}, status=400)
