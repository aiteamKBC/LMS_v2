"""Visit-qualified, audited time additions attributed to one required activity.

The caller holds the learner ownership, identity and signing locks. Evidence
from an unqualified visit cannot become another visit's credit. Activity
attempts, grades, tutor decisions and original timing facts remain immutable.
"""
import hashlib
import json
from datetime import datetime, timedelta, timezone
from django.db import transaction
from old_otjh.service import ServiceError
from .weekly_reading_policy import MAX_SECONDS, UK, capped_sessions, observed_seconds

SOURCE = 'studio_weekly_bridge'
LEGACY_SOURCE = 'studio_weekly_reading'


def decoded(value):
    return json.loads(value) if isinstance(value, str) else value or {}


def first_target(rows, activities):
    """Choose by saved submission order, never by authored/display order."""
    for row in rows:
        component = str(row.get('component_ref') or '')
        if not component:
            matches = [key for key, item in activities.items()
                       if item.get('quizId') is not None and str(item['quizId']) == str(row.get('quiz_ref'))]
            component = matches[0] if len(matches) == 1 else ''
        if component in activities:
            item = activities[component]
            return {'componentId': component, 'progressId': row['id'], 'title': item['title']}
    return None


def aggregate(rows):
    """One budget row per reporting month, including immutable legacy credit."""
    months = {}
    for row in rows:
        month = row['reporting_month']
        combined = months.setdefault(month, {'reporting_month': month, 'actual_seconds': 0, 'source_payload': {'sessions': {}}})
        combined['actual_seconds'] += row['actual_seconds'] or 0
        for sid, receipt in decoded(row['source_payload']).get('sessions', {}).items():
            combined['source_payload']['sessions'][sid] = receipt
    return list(months.values())


def persist(cursor, claims, spans, now, owner):
    from .manual_time_corrections import require_open_month
    context, sid = claims['context'], claims['sessionId']
    def query(sql, params):
        cursor.execute(sql, params)
        names = [field[0] for field in cursor.description] if cursor.description else []
        return [dict(zip(names, row)) for row in cursor.fetchall()] if names else []
    def evidence(key):
        rows = query('SELECT windows FROM learner_activity_timing_drafts WHERE session_id=%s FOR UPDATE', [key])
        return decoded(rows[0]['windows']) if rows else {}
    def store(key, value, seconds=0):
        cursor.execute('''INSERT INTO learner_activity_timing_drafts
            (session_id,token_hash,started_at,windows,elapsed_seconds,updated_at)
            VALUES(%s,%s,%s,%s::jsonb,%s,%s) ON CONFLICT(session_id) DO UPDATE
            SET windows=EXCLUDED.windows,elapsed_seconds=EXCLUDED.elapsed_seconds,updated_at=EXCLUDED.updated_at''',
            [key, hashlib.sha256(key.encode()).hexdigest(), now, json.dumps(value), seconds, now])
    visit_key = 'bridge-visit:' + sid
    visit = evidence(visit_key)
    visit['qualified'] = bool(visit.get('qualified') or (not visit.get('closedAt') and owner['_bridgeNewCompleted']))
    if visit.get('closedAt'):
        cutoff = int(datetime.fromisoformat(visit['closedAt']).timestamp()*1000)
        spans = [[a, min(b, cutoff)] for a, b in spans if a < cutoff]
    visit['months'] = capped_sessions([], visit.get('months', {}), sid, spans, context)
    existing = query('''SELECT id,source_system,source_payload,actual_seconds,reporting_month
        FROM "Learner".learner_progress_entries WHERE learner_id=%s AND module_ref=%s AND week_ref=%s
        AND source_system=ANY(%s) AND accepted IS TRUE AND deleted_at IS NULL''',
        [owner['id'], context['moduleId'], context['weekId'], [SOURCE, LEGACY_SOURCE]])
    for row in existing:
        row['source_payload'] = decoded(row['source_payload'])
    total = sum(row['actual_seconds'] or 0 for row in existing)
    budget = aggregate(existing)
    allocated = capped_sessions(budget, {}, sid, spans, context)
    visit_seconds = sum(month.get(sid, {}).get('milliseconds', 0) // 1000 for month in allocated.values())
    already = sum(row['source_payload'].get('sessions', {}).get(sid, {}).get('milliseconds', 0) // 1000
                  for row in existing)
    if visit['qualified'] and not visit.get('target'):
        activities = {key: owner['_bridgeActivities'][key] for key in owner['_bridgeNewCompleted']}
        rows = query('''SELECT id,component_ref,quiz_ref,submitted_at FROM "Learner".learner_progress_entries
            WHERE learner_id=%s AND deleted_at IS NULL AND submitted_at IS NOT NULL
            AND kind IN ('component','video','quiz') AND passed IS NOT FALSE
            AND (kind<>'quiz' OR passed IS TRUE)
            AND (component_ref=ANY(%s) OR quiz_ref=ANY(%s)) ORDER BY submitted_at,id''',
            [owner['id'], list(activities), [str(a['quizId']) for a in activities.values() if a.get('quizId') is not None]])
        visit['target'] = first_target(rows, activities)
        if not visit['target']:
            raise ServiceError('The completed required activity record is not available yet. Retry to attach your bridge time.',
                               'bridge_target_unavailable', 409)
    target = visit.get('target')
    changed = False
    if visit['qualified'] and target:
        if target['componentId'] not in owner['_bridgeActivities']:
            raise ServiceError('The original required activity needs review. No bridge time was added.', 'bridge_target_changed', 409)
        for month, receipts in sorted(allocated.items()):
            receipt = receipts.get(sid)
            if not receipt:
                continue
            row = next((item for item in existing if item['source_system'] == SOURCE and item['reporting_month'] == month
                        and item['source_payload'].get('bridgeVisit') == sid), None)
            sessions = dict(row['source_payload'].get('sessions', {})) if row else {}
            sessions[sid] = receipt
            seconds = sum(item['milliseconds'] for item in sessions.values()) // 1000
            if seconds <= (row['actual_seconds'] if row else 0):
                continue
            try:
                require_open_month(owner, month, query=query)
            except ServiceError as exc:
                exc.reporting_month = month
                exc.recording_month = now.astimezone(UK).strftime('%Y-%m')
                raise
            if row:
                locked = query('''SELECT id FROM "Learner".learner_progress_entries
                    WHERE id=%s AND learner_id=%s FOR UPDATE NOWAIT''', [row['id'], owner['id']])
                if not locked:
                    raise ServiceError('Bridge time changed. Retry.', 'record_changed', 409)
            start = datetime.fromtimestamp(min(item['start'] for item in sessions.values())/1000, timezone.utc)
            end = max(datetime.fromisoformat(item['declaredAt']) if item.get('declaredAt') else
                      datetime.fromtimestamp(item['end']/1000, timezone.utc) for item in sessions.values())
            metadata = json.dumps({'bridgeTarget': target, 'bridgeVisit': sid, 'weeklyReading': context, 'sessions': sessions})
            source_id = claims['activityId'] + ':' + sid + ':' + month
            canonical_key = f"{SOURCE}:{owner['id']}:{source_id}"
            if row is None:
                cursor.execute('''INSERT INTO "Learner".learner_progress_entries
                    (learner_id,entry_order,kind,module_ref,module_title,week_ref,component_ref,component_title,component_type,
                     submitted_at,declared_completed_at,started_at,feed_kind,feed_action,feed_title,feed_detail,feed_occurred_at,
                     component_link_status,component_link_source,source_system,source_activity_id,canonical_activity_key,
                     activity_status,accepted,actual_seconds,actual_basis,reporting_month,reporting_started_at,
                     reporting_ended_at,reporting_timestamp_label,source_payload)
                    SELECT %s,coalesce(max(entry_order),0)+1,'activity_event',%s,%s,%s,%s,%s,'bridge_time',
                        %s,%s,%s,'activity','recorded',%s,'Bridge time',%s,'resolved_to_current_component','bridge_time',
                        %s,%s,%s,'recorded',true,%s,'signed_weekly_bridge',%s,%s,%s,'Bridge time',%s::jsonb
                    FROM "Learner".learner_progress_entries WHERE learner_id=%s RETURNING id''',
                    [owner['id'], context['moduleId'], context['moduleTitle'], context['weekId'], target['componentId'], target['title'],
                     start, end, start, target['title'], now, SOURCE, source_id, canonical_key, seconds, month,
                     end-timedelta(seconds=seconds), end, metadata, owner['id']])
                progress_id = cursor.fetchone()[0]
                cursor.execute('''INSERT INTO "Learner".learner_activity_sources
                    (learner_id,programme_id,source_system,source_activity_id,canonical_activity_key,activity_type,title,
                     activity_status,completed,accepted,actual_seconds,actual_basis,source_payload,source_updated_at,
                     canonical_progress_id,source_fingerprint)
                    VALUES(%s,%s,%s,%s,%s,'bridge_time',%s,'recorded',false,true,%s,'signed_weekly_bridge',%s::jsonb,%s,%s,%s)''',
                    [owner['id'], owner.get('programme_id'), SOURCE, source_id, canonical_key, target['title'], seconds,
                     metadata, now, progress_id, hashlib.sha256(canonical_key.encode()).hexdigest()])
            else:
                progress_id = row['id']
                cursor.execute('''UPDATE "Learner".learner_progress_entries SET actual_seconds=%s,source_payload=%s::jsonb,
                    declared_completed_at=%s,reporting_started_at=%s,reporting_ended_at=%s,feed_occurred_at=%s,
                    ssot_updated_at=%s WHERE id=%s''', [seconds, metadata, end, end-timedelta(seconds=seconds), end, now, now, progress_id])
                cursor.execute('''UPDATE "Learner".learner_activity_sources SET actual_seconds=%s,source_payload=%s::jsonb,
                    source_updated_at=%s WHERE learner_id=%s AND canonical_progress_id=%s AND source_system=%s AND deleted_at IS NULL''',
                    [seconds, metadata, now, owner['id'], progress_id, SOURCE])
            cursor.execute('''INSERT INTO "Learner".learner_activity_reporting_segments
                (progress_id,learner_id,segment_order,actual_seconds,reporting_started_at,reporting_ended_at,reporting_month)
                VALUES(%s,%s,1,%s,%s,%s,%s) ON CONFLICT(progress_id,segment_order) DO UPDATE
                SET actual_seconds=EXCLUDED.actual_seconds,reporting_started_at=EXCLUDED.reporting_started_at,
                    reporting_ended_at=EXCLUDED.reporting_ended_at''', [progress_id, owner['id'], seconds, end-timedelta(seconds=seconds), end, month])
            changed = True
    if owner.get('_bridgeEndVisit') and not visit.get('closedAt'):
        visit['closedAt'] = now.isoformat()
    store(visit_key, visit, observed_seconds(visit['months']))
    if changed:
        from .progress_cache import bump_learners
        from .response_cache import bump_learner
        transaction.on_commit(lambda: (bump_learners([owner['id']]), bump_learner(claims['learnerKind'], int(claims['learnerId']))), using='enrolment')
    credited = total + max(0, visit_seconds-already) if visit['qualified'] else total
    return {'weeklySeconds': credited, 'weeklyObservedSeconds': min(MAX_SECONDS, total+max(0, visit_seconds-already)),
            'visitSeconds': visit_seconds, 'weeklyLimitSeconds': MAX_SECONDS, 'pendingRequiredActivity': not visit['qualified'],
            'activityName': 'Bridge time', 'bridgeTarget': target, 'bridgeSaved': changed}
