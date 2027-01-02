"""Studio reading is canonical non-curriculum progress, never a planned component."""
import hashlib
import json
from datetime import datetime, timedelta, timezone as utc
from zoneinfo import ZoneInfo
from django.db import connections, transaction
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


def scope(request, kind, learner_id, ref):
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
    return {'moduleId': module_id, 'weekId': week_id, 'title': 'Reading of ' + week['title'], 'moduleTitle': module['title']}


def require_checkpoint_scope(cursor, claims, owner):
    """Recheck the signed week's current assignment, without a dashboard read.

    Session creation resolves the displayed calendar/title once. A heartbeat
    still checks current identity, lifecycle and normalized plan membership;
    the signed context is never permission to keep studying a removed week.
    """
    from .weekly_certificate import parse_week_ref
    module_id, week_id = parse_week_ref(claims['activityId'])
    if (claims['context']['moduleId'], claims['context']['weekId']) != (module_id, week_id):
        raise ServiceError('Reading identity needs review.', 'identity_review_required', 409)
    cursor.execute('''SELECT l.lifecycle_status,u."Learner_type",EXISTS(
        SELECT 1 FROM "Learner".learner_training_plan_modules pm
        JOIN "Learner".learner_training_plan_weeks pw ON pw.plan_module_id=pm.id
        JOIN curriculum.weeks w ON w.id=pw.curriculum_week_id
        JOIN curriculum.modules m ON m.module_catalogue_id=pm.curriculum_module_id
        WHERE pm.learner_id=l.id AND pm.retired_at IS NULL AND pm.curriculum_module_id=%s AND pw.curriculum_week_id=%s)
        FROM "Learner".learners l JOIN enrolment."Created_users" u ON u.id=l.enrolment_id
        WHERE l.id=%s AND l.enrolment_id=%s''', [module_id, week_id, owner['id'], int(claims['learnerId'])])
    row = cursor.fetchone()
    if not row or row[1] != claims['learnerKind']:
        raise ServiceError('Learner identity changed.', 'identity_review_required', 409)
    if row[0] != 'active':
        raise ServiceError('Your learner profile must be active.', 'learner_profile_inactive', 409)
    if not row[2]:
        raise ServiceError('Week not found in your plan.', 'not_found', 404)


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


def prepare_checkpoint(claims):
    """Fresh full assignment authorization before acquiring timing ownership."""
    from . import canonical_learning as canonical
    owner = canonical.require_profile(int(claims['learnerId']))
    if owner['learner_type'] != claims['learnerKind']:
        raise ServiceError('Learner identity changed.', 'identity_review_required', 409)
    with connections['enrolment'].cursor() as cursor:
        require_checkpoint_scope(cursor, claims, owner)
    return owner


def persist(cursor, claims, spans, now, *, owner=None):
    from .manual_time_corrections import require_open_month
    from .timing_ownership import merged
    owner = owner if owner is not None else prepare_checkpoint(claims)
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
    cursor.execute('SELECT lifecycle_status,enrolment_id FROM "Learner".learners WHERE id=%s FOR UPDATE NOWAIT', [owner['id']])
    identity = cursor.fetchone()
    if not identity or identity != ('active', int(claims['learnerId'])):
        raise ServiceError('Learner identity changed.', 'identity_review_required', 409)
    require_checkpoint_scope(cursor, claims, owner)
    context = claims['context']
    months = monthly_intervals(spans)
    def query(sql, params):
        cursor.execute(sql, params)
        names = [field[0] for field in cursor.description] if cursor.description else []
        return [dict(zip(names, row)) for row in cursor.fetchall()] if names else []
    changed = False
    for month, intervals in sorted(months.items()):
        source_id = claims['activityId'] + ':' + month
        canonical_key = SOURCE + ':' + str(owner['id']) + ':' + source_id
        # This transaction already owns the learner timing lock. Every writer
        # of this category follows this order before taking monthly signoff locks.
        rows = query('''SELECT id,source_payload,actual_seconds FROM "Learner".learner_progress_entries
            WHERE learner_id=%s AND source_system=%s AND source_activity_id=%s AND deleted_at IS NULL''',
            [owner['id'], SOURCE, source_id])
        if len(rows) > 1:
            raise ServiceError('Reading identity needs review.', 'identity_review_required', 409)
        row = rows[0] if rows else None
        metadata = row['source_payload'] if row else {'weeklyReading': context, 'sessions': {}}
        if isinstance(metadata, str):
            metadata = json.loads(metadata)
        sessions = metadata['sessions']
        receipt = {'milliseconds': sum(b-a for a,b in merged(intervals)), 'start': intervals[0][0], 'end': intervals[-1][1]}
        prior = sessions.get(claims['sessionId'])
        if prior and prior['milliseconds'] >= receipt['milliseconds']:
            continue  # Idempotent retry does not alter a signed/locked month.
        try:
            require_open_month(owner, month, query=query)
        except ServiceError as exc:
            # Identify the actual observed month which failed, not the scheduled
            # week or the month of some other progress entry. No partial write.
            exc.reporting_month = month
            exc.recording_month = recording_month(now)['recordingMonth']
            raise
        # Match monthly writers: acquire the reporting scope before row locks.
        # Taking a progress row first can deadlock a concurrent month signoff.
        if row:
            locked = query('''SELECT id,source_payload FROM "Learner".learner_progress_entries
                WHERE id=%s AND learner_id=%s AND source_system=%s AND deleted_at IS NULL FOR UPDATE NOWAIT''',
                [row['id'], owner['id'], SOURCE])
            if len(locked) != 1 or locked[0]['source_payload'] != row['source_payload']:
                raise ServiceError('Reading evidence changed. Retry to reload it.', 'record_changed', 409)
        sessions[claims['sessionId']] = receipt
        seconds = sum(item['milliseconds'] for item in sessions.values())//1000
        start = datetime.fromtimestamp(min(item['start'] for item in sessions.values())/1000, utc.utc)
        end = datetime.fromtimestamp(max(item['end'] for item in sessions.values())/1000, utc.utc)
        # Reporting segments are whole-second duration allocations. A cumulative
        # reading entry is not a claim of uninterrupted wall-clock activity:
        # exact observed intervals remain in the signed ownership evidence.
        # Anchor this month's allocation to its last observation, within the
        # same month. Keep the broader observed range on the progress entry.
        allocated_start = end - timedelta(seconds=seconds)
        encoded = json.dumps(metadata, separators=(',', ':'))
        if row is None:
            cursor.execute('''INSERT INTO "Learner".learner_progress_entries
                (learner_id,entry_order,kind,module_ref,module_title,week_ref,component_title,component_type,
                 submitted_at,started_at,feed_kind,feed_action,feed_title,feed_detail,feed_occurred_at,
                 component_link_status,component_link_source,source_system,source_activity_id,canonical_activity_key,
                 activity_status,accepted,actual_seconds,actual_basis,reporting_month,reporting_started_at,
                 reporting_ended_at,reporting_timestamp_label,source_payload)
                SELECT %s,coalesce(max(entry_order),0)+1,%s,%s,%s,%s,%s,%s,%s,%s,'activity','recorded',%s,'',%s,
                    'non_component_activity','none',%s,%s,%s,'recorded',true,%s,'signed_weekly_reading',%s,%s,%s,'Accumulated reading time',%s::jsonb
                FROM "Learner".learner_progress_entries WHERE learner_id=%s RETURNING id''',
                [owner['id'], KIND, context['moduleId'], context['moduleTitle'], context['weekId'], context['title'], KIND,
                 start, start, context['title'], end, SOURCE, source_id, canonical_key, seconds, month, start, end, encoded, owner['id']])
            progress_id = cursor.fetchone()[0]
            cursor.execute('''INSERT INTO "Learner".learner_activity_sources
                (learner_id,programme_id,source_system,source_activity_id,canonical_activity_key,activity_type,title,
                 activity_status,completed,accepted,actual_seconds,actual_basis,source_payload,source_updated_at,
                 canonical_progress_id,source_fingerprint)
                VALUES(%s,%s,%s,%s,%s,%s,%s,'recorded',false,true,%s,'signed_weekly_reading',%s::jsonb,%s,%s,%s)''',
                [owner['id'], owner.get('programme_id'), SOURCE, source_id, canonical_key, KIND, context['title'], seconds,
                 encoded, now, progress_id, hashlib.sha256(canonical_key.encode()).hexdigest()])
        else:
            progress_id = row['id']
            cursor.execute('''UPDATE "Learner".learner_progress_entries SET actual_seconds=%s,source_payload=%s::jsonb,
                reporting_started_at=%s,reporting_ended_at=%s,feed_occurred_at=%s,ssot_updated_at=%s WHERE id=%s''',
                [seconds, encoded, start, end, end, now, progress_id])
            cursor.execute('''UPDATE "Learner".learner_activity_sources SET actual_seconds=%s,source_payload=%s::jsonb,
                source_updated_at=%s WHERE learner_id=%s AND canonical_progress_id=%s AND source_system=%s AND deleted_at IS NULL''',
                [seconds, encoded, now, owner['id'], progress_id, SOURCE])
        if seconds:
            cursor.execute('''INSERT INTO "Learner".learner_activity_reporting_segments
                (progress_id,learner_id,segment_order,actual_seconds,reporting_started_at,reporting_ended_at,reporting_month)
                VALUES(%s,%s,1,%s,%s,%s,%s) ON CONFLICT(progress_id,segment_order) DO UPDATE
                SET actual_seconds=EXCLUDED.actual_seconds,reporting_started_at=EXCLUDED.reporting_started_at,
                    reporting_ended_at=EXCLUDED.reporting_ended_at''',
                [progress_id, owner['id'], seconds, allocated_start, end, month])
        changed = True
    if changed:
        from .progress_cache import bump_learners
        from .response_cache import bump_learner
        transaction.on_commit(lambda: (bump_learners([owner['id']]), bump_learner(claims['learnerKind'], int(claims['learnerId']))), using='enrolment')
    cursor.execute('''SELECT coalesce(sum(actual_seconds),0) FROM "Learner".learner_progress_entries
        WHERE learner_id=%s AND source_system=%s AND module_ref=%s AND week_ref=%s AND accepted IS TRUE AND deleted_at IS NULL''',
        [owner['id'], SOURCE, context['moduleId'], context['weekId']])
    return {'weeklySeconds': int(cursor.fetchone()[0]), 'activityName': context['title']}


@learner_self_only(kwarg='pk')
def start(request, kind, pk):
    from .time_tracking import TrackingSessionError
    if request.method == 'GET':
        from django.utils import timezone
        response = JsonResponse({'csrfToken': get_token(request), **recording_month(timezone.now())})
        response['Cache-Control'] = 'private, no-store'
        return response
    if request.method != 'POST':
        return JsonResponse({'error': 'Method not allowed.'}, status=405)
    try:
        payload = json.loads(request.body)
        if not isinstance(payload, dict) or payload.get('timingProtocol') != 1:
            return JsonResponse({'error': 'Please refresh this page before starting study timing.', 'code': 'timing_client_refresh_required'}, status=409)
        ref = payload.get('activityId')
        context = scope(request, kind, pk, ref)
        from .time_tracking import issue_tracking_session
        session = issue_tracking_session(activity_kind='weekly_reading', activity_id=ref, learner_kind=kind,
            learner_id=pk, counting_mode='visible_page', persistent=True, ownership=True, context=context)
        session['csrfToken'] = get_token(request)
        return JsonResponse(session)
    except ServiceError as exc:
        return JsonResponse({'error': str(exc), 'code': exc.code}, status=exc.status)
    except TrackingSessionError as exc:
        if exc.code == 'timing_busy':
            return JsonResponse({'error': str(exc), 'code': exc.code}, status=409)
        return JsonResponse({'error': 'Invalid assigned week.'}, status=400)
    except (ValueError, TypeError):
        return JsonResponse({'error': 'Invalid assigned week.'}, status=400)
