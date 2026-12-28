"""Read-only Engagement calls. Never associate people by name, number or time."""
from collections import defaultdict
import logging
import os

import psycopg
from django.conf import settings

from .hub_sources import ATTENDEE_EXCLUDED_AT, external, lms

log = logging.getLogger(__name__)


def duration(seconds):
    if seconds is None:
        return 'Duration unavailable'
    minutes, remainder = divmod(int(seconds), 60)
    return f'{minutes}:{remainder:02}'


# Outlook reminders use iCalUId, while LMS bookings store the Graph event id.
# Review tickets can cover several reviews. Never expand those into individual calls.
LINKED_CALLS = """
WITH tickets AS (
    SELECT t.id, lower(trim(t.learner_email)) learner,
      t.source_data->>'booking_source' AS source,
      t.source_data->>'booking_id' AS booking,
      t.source_data->>'session_type' AS kind,
      CASE WHEN jsonb_typeof(t.source_data->'review_refs')='array'
           THEN t.source_data->'review_refs' END AS refs,
      t.source_data->>'review_type' AS review_type, t.source_type
    FROM public.callcenter_case t
    WHERE t.source_type IN ('reminder','pr','mcm','pr_missed','mcm_missed','signature')
), targets AS (
    SELECT t.id, t.learner, t.kind, lower(trim(r.coach_email)) AS owner,
           'event:' || r.event_id AS ref
    FROM tickets t JOIN public.callcenter_review_meeting r ON r.ical_uid=t.booking
    WHERE t.source_type='reminder' AND t.source='outlook' AND r.status='scheduled'
      AND t.kind=r.review_type AND lower(trim(r.learner_email))=t.learner
      AND nullif(trim(r.coach_email),'') IS NOT NULL
    UNION ALL
    SELECT id, learner, kind, NULL,
      CASE source WHEN 'newera.meetings' THEN 'meeting:'
                  WHEN 'coaches_data' THEN 'event:'
                  WHEN 'Learner.coach_calendar_event' THEN 'booking:' END || booking
    FROM tickets WHERE source_type='reminder' AND kind IN ('pr','mcm')
      AND source IN ('newera.meetings','coaches_data','Learner.coach_calendar_event')
    UNION ALL
    SELECT id, learner,
      CASE WHEN source_type IN ('pr','pr_missed','signature')
             AND review_type IN ('Progress Review','Progress Review (+ Skills Radar)') THEN 'pr'
           WHEN source_type IN ('mcm','mcm_missed','signature')
             AND review_type='Monthly Coaching Meeting' THEN 'mcm' END,
      NULL, refs->>0
    FROM tickets WHERE source_type<>'reminder' AND jsonb_array_length(refs)=1
)
SELECT c.id::text id, t.ref, t.learner, t.kind, t.owner,
  coalesce(nullif(btrim(concat_ws(' ',u.first_name,u.last_name)),''),g.display_name,'Unknown') employee,
  c.answered_at IS NOT NULL answered, c.duration_seconds seconds,
  (c.started_at AT TIME ZONE 'Europe/London')::date date,
  to_char(c.started_at AT TIME ZONE 'Europe/London','HH24:MI') AS time,
  CASE WHEN NOT EXISTS (
      SELECT 1 FROM public.dashboard_zoom_phone_call other
      WHERE other.zoom_account_id=c.zoom_account_id AND other.call_id=c.call_id AND other.id<>c.id
  ) THEN ARRAY(
      SELECT r.duration_seconds FROM public.dashboard_zoom_phone_recording r
      WHERE r.zoom_account_id=c.zoom_account_id AND r.call_id=c.call_id ORDER BY r.started_at,r.id
  ) END recordings
FROM targets t
JOIN public.callcenter_case_call cc ON cc.ticket_id=t.id
JOIN public.callcenter_call_match m ON m.id=cc.match_id AND lower(trim(m.learner_email))=t.learner
JOIN public.dashboard_zoom_phone_call c ON c.id=m.call_id
JOIN public.callcenter_agent g ON g.id=m.agent_id
LEFT JOIN public.auth_user u ON u.id=g.user_id
WHERE t.ref=ANY(%s)
ORDER BY c.started_at DESC NULLS LAST,c.id DESC
"""


def linked_calls(sessions):
    """Batch lookup. An absent key means unknown coverage, an empty list means checked."""
    if not os.environ.get('ENGAGEMENT_DATABASE_URL') or settings.INTEGRATIONS_TEST_MODE:
        return {}
    keys = defaultdict(set)
    scope = {}
    for row in sessions:
        b = row.get('lms')
        if not (b and row.get('uniqueMeeting') and row.get('call_learner')
                and b.get('graph_event_id') and b.get('owner') and b.get('booking')):
            continue
        sid = row['id']
        scope[sid] = (row['call_learner'], row['kind'].lower(), b['owner'])
        keys['event:' + b['graph_event_id']].add(sid)
        keys['booking:' + str(b['booking'])].add(sid)
        if row.get('meeting_id'):
            keys['meeting:' + str(row['meeting_id'])].add(sid)
        if row.get('call_review'):
            keys[row['call_review']].add(sid)
    if not keys:
        return {}
    try:
        rows = external('calls', LINKED_CALLS, [list(keys)])
    except (psycopg.Error, ValueError, OSError) as exc:
        log.warning('Quality call links unavailable (%s)', type(exc).__name__)
        return {}
    linked = {sid: {} for sid in scope}
    for call in rows:
        owners = keys.get(call['ref'], set())
        if len(owners) != 1 or call['recordings'] is None:
            for sid in owners:
                linked.pop(sid, None)
            continue
        sid = next(iter(owners))
        learner, kind, owner = scope[sid]
        if (call['learner'] != learner or call['kind'] != kind
                or (call['owner'] is not None and call['owner'] != owner)):
            linked.pop(sid, None)
            continue
        # Several tickets for the same session can point at one phone call.
        if sid in linked:
            linked[sid][call['id']] = dict(
                id=call['id'], employee=call['employee'], answered=call['answered'],
                date=call['date'], time=call['time'], duration=duration(call['seconds']),
                recordings=[duration(v) if v is not None else '' for v in call['recordings']])
    return {sid: list(calls.values()) for sid, calls in linked.items()}


# The case points at the original attendance record. A catch-up or alternative
# occurrence on that case is a different event, not evidence of another link.
ATTENDANCE_CALLS = """
SELECT c.id::text id, t.source_data->>'attendance_key' AS ref,
       lower(trim(t.learner_email)) learner, t.overdue_since session_date,
       t.source_data->>'module' AS module,
       t.source_data #>> '{lms_absence_report,ledger_id}' AS ledger,
       coalesce(nullif(btrim(concat_ws(' ',u.first_name,u.last_name)),''),g.display_name,'Unknown') employee,
       c.answered_at IS NOT NULL answered, c.duration_seconds seconds,
       (c.started_at AT TIME ZONE 'Europe/London')::date date,
       to_char(c.started_at AT TIME ZONE 'Europe/London','HH24:MI') AS time
FROM public.callcenter_case t
JOIN public.callcenter_case_call cc ON cc.ticket_id=t.id
JOIN public.callcenter_call_match m ON m.id=cc.match_id AND lower(trim(m.learner_email))=lower(trim(t.learner_email))
JOIN public.dashboard_zoom_phone_call c ON c.id=m.call_id
JOIN public.callcenter_agent g ON g.id=m.agent_id
LEFT JOIN public.auth_user u ON u.id=g.user_id
WHERE t.source_type='attendance' AND nullif(trim(t.learner_email),'') IS NOT NULL
  AND nullif(t.source_data->>'attendance_key','') IS NOT NULL
  AND t.source_data->>'test' IS DISTINCT FROM 'true'
"""
CALL_ORDER = ' ORDER BY c.started_at DESC NULLS LAST,c.id DESC'

# Limit the candidate phone IDs, not the tickets: a shared call can also
# cover other dates. The full attendance check below still decides each link.
CALLS_ON_REGISTER_DATES = """
AND c.id IN (
    SELECT cm.call_id
    FROM public.callcenter_case ticket
    JOIN public.callcenter_case_call link ON link.ticket_id=ticket.id
    JOIN public.callcenter_call_match cm ON cm.id=link.match_id
    WHERE ticket.source_type='attendance' AND ticket.overdue_since=ANY(%s)
)
"""

# Resolve legacy keys only through the LMS's explicit, unambiguous crosswalk.
# Never infer an occurrence from learner, module and date alone.
LECTURE_ATTENDANCE = """
WITH legacy_map AS MATERIALIZED (
    SELECT legacy.key, b.lms_occurrence_ids[1] occurrence_id, lower(trim(b.learner_email)) learner,
           b.session_date, b.lms_records
    FROM public.kbc_combined_attendance b
    CROSS JOIN LATERAL jsonb_each(b.legacy_records) legacy
    WHERE b.is_current AND NOT b.identity_conflict AND cardinality(b.lms_occurrence_ids)=1
      AND b.lms_record_count=1 AND legacy.key=ANY(%s) AND legacy.value->>'key'=legacy.key
), refs AS (
    SELECT id::text ref, id attendance_id
    FROM curriculum.live_session_learner_attendance WHERE id=ANY(%s)
    UNION ALL
    SELECT b.key, a.id
    FROM legacy_map b
    JOIN curriculum.live_session_learner_attendance a ON a.occurrence_id=b.occurrence_id
      AND lower(trim(a.learner_email))=b.learner AND a.session_date=b.session_date
      AND b.lms_records ? a.id::text
)
SELECT refs.ref, lower(trim(a.learner_email)) learner, a.session_date, m.title, m.group_name AS "group",
       o.id::text id, (coalesce(o.actual_start,o.scheduled_start) AT TIME ZONE 'Europe/London')::date date,
       x.id::text ledger, """ + ATTENDEE_EXCLUDED_AT + """ AS excluded_at
FROM refs JOIN curriculum.live_session_learner_attendance a ON a.id=refs.attendance_id
JOIN curriculum.live_session_occurrences o ON o.id=a.occurrence_id AND o.live_session_id=a.live_session_id
JOIN curriculum.live_sessions s ON s.id=o.live_session_id AND s.module_catalogue_id=a.module_catalogue_id
JOIN curriculum.modules m ON m.module_catalogue_id=s.module_catalogue_id
LEFT JOIN curriculum.live_session_absences x ON x.occurrence_id=o.id AND x.learner_profile_id=a.learner_profile_id
WHERE m.deleted_at IS NULL AND NOT coalesce(m.is_programme_deleted,false)
  AND lower(coalesce(o.status,'')) NOT IN ('cancelled','canceled')
  AND coalesce(nullif(a.attendance_source_occurrence_id,''),a.occurrence_id)=a.occurrence_id
"""


def lecture_calls(lecture=None):
    """Return each matched phone call once, with only its verified lecture links."""
    if settings.INTEGRATIONS_TEST_MODE or not os.environ.get('ENGAGEMENT_DATABASE_URL'):
        return {'lectureCalls': None}
    if lecture is None:
        calls = external('calls', ATTENDANCE_CALLS + CALL_ORDER)
    else:
        dates = lms("""
            SELECT DISTINCT session_date FROM curriculum.live_session_learner_attendance
            WHERE occurrence_id=%s AND session_date IS NOT NULL
        """, [lecture])
        if not dates:
            return {'lectureCalls': []}
        calls = external('calls', ATTENDANCE_CALLS + CALLS_ON_REGISTER_DATES + CALL_ORDER,
                         [[r['session_date'] for r in dates]])
    refs = {c['ref'] for c in calls}
    if not refs:
        return {'lectureCalls': []}
    ids = [int(k) for k in refs if k.isascii() and k.isdigit() and len(k) <= 19 and int(k) < 2**63]
    legacy = [k for k in refs if not k.isdigit()]
    index = defaultdict(list)
    for row in lms(LECTURE_ATTENDANCE, [legacy, ids]):
        index[row['ref'], row['learner'], row['session_date']].append(row)

    linked = {}
    for call in calls:
        if not (call['learner'] and call['session_date'] and call['module']):
            continue
        candidates = index[call['ref'], call['learner'], call['session_date']]
        if len({row['id'] for row in candidates}) != 1 or any(row.get('excluded_at') for row in candidates):
            continue
        for row in candidates:
            if row['title'] != call['module'] or (call['ledger'] and call['ledger'] != row['ledger']):
                continue
            if call['id'] not in linked:
                linked[call['id']] = dict(id=call['id'], employee=call['employee'], answered=call['answered'],
                                          date=call['date'], time=call['time'], duration=duration(call['seconds']),
                                          lectures={})
            linked[call['id']]['lectures'][row['id']] = {k: row[k] for k in ('id', 'date', 'title', 'group')}
    return {'lectureCalls': [dict(c, lectures=list(c['lectures'].values())) for c in linked.values()
                             if lecture is None or lecture in c['lectures']]}
