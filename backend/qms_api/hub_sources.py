"""Read only. Booking, event, owner, learner and session kind must all agree."""
from collections import Counter
from datetime import date, datetime
from hashlib import sha256
import json
import os
from zoneinfo import ZoneInfo

import psycopg
from psycopg.rows import dict_row
from django.db import connection
from coach_api.migrated_session_scope import booking_fingerprint
from coach_api.models import ReviewBookingReschedule
from coach_api.recordings_saved_evidence import source_dsn
from coach_api.review_attendance_display import outcome, read_evidence

UK = ZoneInfo('Europe/London')
START = date(2026, 10, 1)
KINDS = {'progress_review': 'PR', 'monthly_coaching': 'MCM'}
MISSED = 'Missed'


def digest(data):
    return sha256(json.dumps(data, default=str, sort_keys=True).encode()).hexdigest()


def external(key, query, params=()):
    uri = source_dsn() if key == 'sessions' else os.environ.get('ENGAGEMENT_DATABASE_URL', '').strip()
    if key == 'calls':
        uri = uri.removeprefix('psql ').strip().strip('"').strip("'").strip()
    if not uri:
        raise ValueError('Source unavailable')
    with psycopg.connect(uri, connect_timeout=8, autocommit=True, row_factory=dict_row) as db:
        with db.transaction():
            db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
            db.execute("SET LOCAL statement_timeout = '20s'")
            cursor = db.execute(query, params)
            rows = cursor.fetchall()
            for column in cursor.description:
                if column.type_code in (114, 3802):
                    for row in rows:
                        value = row[column.name]
                        if isinstance(value, (str, bytes)):
                            row[column.name] = json.loads(value)
            return rows


def lms(query, params=()):
    with connection.cursor() as cursor:
        cursor.execute(query, params)
        keys = [col[0] for col in cursor.description]
        return [dict(zip(keys, row)) for row in cursor.fetchall()]


def excluded_profiles():
    """Resolve internal accounts locally. Only unshared emails can identify external records."""
    return lms("""
        SELECT l.id::text learner_key,
               CASE WHEN NOT EXISTS (
                   SELECT 1 FROM "Learner".learners other
                   WHERE other.id <> l.id AND lower(trim(other.email)) = lower(trim(l.email))
               ) THEN nullif(lower(trim(l.email)), '') END email
        FROM qms_hub_learner_exclusion x JOIN "Learner".learners l ON l.uuid=x.learner_uuid
    """)


# Resolve the register by profile ID, retaining every row for identity conflict checks.
ATTENDEE_EXCLUDED_AT = """
    (SELECT x.created_at FROM qms_hub_learner_exclusion x
     JOIN "Learner".learners l ON l.uuid=x.learner_uuid WHERE l.id=a.learner_profile_id)
"""


BOOKINGS = """
SELECT e.id::text booking, e.event_key, e.graph_event_id, lower(trim(e.owner_email)) AS owner,
 lower(coalesce(nullif(trim(e.learner_email),''),trim(l.email))) AS call_learner,
 CASE WHEN starts_with(e.event_key,'imported-review:') THEN (
   SELECT 'reviews:' || min(rr.id)::text FROM "Learner".reviews rr
   WHERE rr.learner_id=e.learner_id AND e.event_key='imported-review:' || rr.aptem_review_id
   HAVING count(*)=1
 ) WHEN i.calendar_event_id=e.id AND i.review_template_id=e.review_template_id
   THEN 'instance:' || i.id::text END AS call_review,
 e.learner_id::text learner_key, e.scheduled_date, e.target_date, e.review_completed_at,
 e.event_type, e.owner_name, l.full_name, u.id AS enrolment_id, l.lifecycle_status,
 l.programme_id, p.name programme, p.ksb_profile_source_id, i.programme_id instance_programme,
 e.review_instance_id, e.status,
 (i.id IS NOT NULL AND i.calendar_event_id=e.id AND i.review_template_id=e.review_template_id
  AND NOT starts_with(e.event_key,'imported-review:')) native
FROM "Learner".coach_calendar_event e
JOIN "Learner".learners l ON l.id=e.learner_id
LEFT JOIN enrolment."Created_users" u ON u.id=l.enrolment_id AND u.uuid=l.uuid
LEFT JOIN curriculum.programmes p ON p.programme_id=l.programme_id
LEFT JOIN curriculum.review_instances i ON i.id=e.review_instance_id AND i.learner_id=e.learner_id
WHERE e.event_type IN ('progress-review','mcr')
AND e.scheduled_date <= %s AND lower(coalesce(e.status,'')) NOT IN ('cancelled','canceled')
"""

DETAIL_FIELDS = """
 s.manager_name,s.manager_email,m.subject,s.group_name,
 (SELECT jsonb_object_agg(ar.graph_record_id,ar.role)
  FROM public.attendance_records ar WHERE ar.report_id::text=att.ref
    AND att.n=1 AND ar.graph_record_id IS NOT NULL) AS meeting_roles,
"""
LEGACY_COLUMNS = """,
 a.ai_status, a.prompt_version, a.id::text AS report_id,
 (a.ai_status='completed' AND jsonb_typeof(a.report)='object' AND a.report<>'{}'::jsonb) completed,
 lower(a.report #>> '{overall_rating,rag}') rag,
 a.report #>> '{overall_rating,average_rating}' score,
 CASE WHEN jsonb_typeof(a.metrics)='array' THEN
 (select jsonb_agg(jsonb_build_array(x->>'metric',lower(x->>'rag'))) from jsonb_array_elements(a.metrics) x)
 END metrics
"""
OCCURRENCE_QUERY = """
SELECT /* detail */ s.id::text AS id,s.component_type,s.actual_start_at,s.actual_end_at,s.planned_date,
 s.meeting_id::text,s.learner_attended,lr.booking_id::text booking,lr.learner_lms_id::text learner_key,
 m.event_id, lower(trim(m.coach_email)) AS owner, m.is_cancelled,
 t.n, t.latest, t.synced, s.learner_name,s.coach_name,s.program_name,
 att.n AS attendance_count, att.begins, att.ends, att.ref AS attendance_ref /* legacy */
FROM public.all_sessions_cache_v2 s
JOIN public.all_sessions_cache b ON b.id=s.id AND b.superseded_by_id IS NULL
LEFT JOIN public.lms_reviews lr ON lr.id=b.lms_review_id
LEFT JOIN public.meetings m ON m.id=s.meeting_id
LEFT JOIN (SELECT meeting_id,count(*) n,min(meeting_start_at) begins,max(meeting_end_at) ends,
 min(id::text) ref FROM public.attendance_reports WHERE status='synced' GROUP BY meeting_id) att
 ON att.meeting_id=m.id
LEFT JOIN (SELECT meeting_id,count(*) n,max(updated_at) latest,
 bool_and(status='synced') synced FROM public.meeting_transcripts GROUP BY meeting_id) t ON t.meeting_id=m.id
LEFT JOIN public.report_ai a ON a.session_id=s.id AND a.component_type=s.component_type
WHERE s.component_type IN ('progress_review','monthly_coaching')
AND s.actual_start_at IS NOT NULL
"""
OCCURRENCES = OCCURRENCE_QUERY.replace('/* legacy */', LEGACY_COLUMNS)
ORDER = ' ORDER BY s.actual_start_at DESC,s.id'

# Keep conflicts outside the window, including meetings that would prevent a
# separate LMS-only occurrence. Old unrelated rows need not cross the network.
RECENT_OCCURRENCES = f"""
WITH candidates AS MATERIALIZED ({OCCURRENCE_QUERY}),
recent AS (SELECT meeting_id, booking FROM candidates WHERE actual_start_at >= %s)
SELECT * FROM candidates
WHERE actual_start_at >= %s
   OR meeting_id IN (SELECT meeting_id FROM recent)
   OR booking IN (SELECT booking FROM recent)
   OR event_id = ANY(%s)
   OR id IN (SELECT id FROM candidates GROUP BY id HAVING count(*) > 1)
ORDER BY actual_start_at DESC,id
"""

# A planned slot or a completed form alone cannot establish a meeting. Match
# saved reports to the actual booking, excluding prior uses of a moved link.
LMS_REPORTS = """
SELECT e.id::text booking, a.id::text report_key, a.graph_report_id,
 a.meeting_start_datetime begins,a.meeting_end_datetime ends,
 i.id IS NOT NULL AS native, t.n, t.latest, t.artifact
FROM "Learner".coach_calendar_event e
JOIN "Coach".coach_meeting_attendance_reports a ON a.calendar_event_id=e.id
 AND a.event_key=e.event_key AND a.graph_event_id=e.graph_event_id
 AND lower(trim(a.owner_email))=lower(trim(e.owner_email))
LEFT JOIN curriculum.review_instances i ON i.calendar_event_id=e.id AND i.learner_id=e.learner_id
 AND i.id=e.review_instance_id AND i.review_template_id=e.review_template_id
 AND NOT starts_with(e.event_key,'imported-review:')
LEFT JOIN LATERAL (
 SELECT count(*) n, max(t.updated_at) latest, min(t.id::text) artifact
 FROM "Coach".coach_meeting_artifacts t
 WHERE t.calendar_event_id=e.id AND t.event_key=e.event_key AND t.graph_event_id=e.graph_event_id
 AND lower(trim(t.owner_email))=lower(trim(e.owner_email)) AND t.artifact_type='transcript'
 AND t.transcript_vtt<>'' AND t.created_datetime<a.meeting_end_datetime
 AND t.end_datetime>a.meeting_start_datetime AND t.end_datetime>t.created_datetime
) t ON true
WHERE e.event_type IN ('progress-review','mcr') AND e.graph_event_id<>'' AND trim(e.owner_email)<>''
 AND a.meeting_start_datetime >= %s AND a.meeting_end_datetime <= %s
 AND a.meeting_end_datetime > a.meeting_start_datetime
 AND a.meeting_end_datetime > ((e.scheduled_date + e.scheduled_time) AT TIME ZONE 'Europe/London')
 AND a.meeting_start_datetime < ((e.scheduled_date + e.scheduled_time) AT TIME ZONE 'Europe/London')
      + make_interval(mins=>coalesce(nullif(e.duration_minutes,0),60))
"""

# Include competing links when opening one record. Otherwise a duplicate
# booking or meeting could pass verification only in the detail view.
RELATED = """
AND EXISTS (
 SELECT 1 FROM public.all_sessions_cache_v2 target
 JOIN public.all_sessions_cache cache ON cache.id=target.id AND cache.superseded_by_id IS NULL
 JOIN public.lms_reviews review ON review.id=cache.lms_review_id
 WHERE target.id=%s::uuid AND (target.meeting_id=s.meeting_id OR review.booking_id=lr.booking_id)
)
"""


def matched(row, booking):
    return bool(booking and row['event_id'] and row['owner'] and not row['is_cancelled']
                and row['event_id'] == booking['graph_event_id']
                and row['owner'] == booking['owner']
                and row['learner_key'] == booking['learner_key']
                and KINDS[row['component_type']] == ('PR' if booking['event_type'] == 'progress-review' else 'MCM'))


def ended(row, now):
    return bool(row['lms'] and row['uniqueMeeting'] and row['attendance_count'] == 1
                and row['begins'] and row['ends'] and row['begins'] < row['ends'] <= now
                and row['begins'].astimezone(UK).date() == row['date']
                and row['actual_end_at'] and row['actual_start_at'] < row['actual_end_at']
                and row['begins'] < row['actual_end_at'] and row['ends'] > row['actual_start_at'])


def local_occurrence(b, report):
    key = 'lms-' + report['report_key']
    kind = 'PR' if b['event_type'] == 'progress-review' else 'MCM'
    block = ('Check programme' if not b['enrolment_id'] or not b['ksb_profile_source_id']
             or b['instance_programme'] not in (None,b['programme_id']) else
             'Check transcript' if report['n'] != 1 else
             'Check timing' if kind == 'PR' and not b['target_date'] else '')
    return dict(**report, id=key, kind=kind, lms=b, uniqueMeeting=True, ended=True,
                date=report['begins'].astimezone(UK).date(), actual_start_at=report['begins'],
                actual_end_at=report['ends'], attendance_count=1, attendance_ref=key,
                synced=report['n']==1, completed=False, block=block, sourceVersion=digest([b,report]))


def apply_attendance(rows):
    """Use the coach's current learner verdict, including corrections and reschedules."""
    candidates = [r for r in rows if r.get('ended') and r['date'] >= START]
    if not candidates:
        return
    records, reports, links = read_evidence([r['event_key'] for r in candidates])
    # Prime only empty histories in bulk. Moved bookings still go through the
    # coach reader's full archived-evidence checks.
    moved = set(ReviewBookingReschedule.objects.filter(
        calendar_event_id__in=[rec.pk for rec in records.values()]
    ).values_list('calendar_event_id', flat=True))
    for row in candidates:
        b = row['lms']
        key = row['event_key']
        rec = records.get(key)
        if (not rec or str(rec.pk) != b['booking'] or str(rec.learner_id) != b['learner_key']
                or rec.graph_event_id != b['graph_event_id'] or rec.owner_email.strip().lower() != b['owner']
                or rec.scheduled_date != b['scheduled_date'] or rec.event_type != b['event_type']):
            row['block'] = 'Verify LMS booking'
            continue
        if rec.pk not in moved:
            rec._reschedule_history_cache = (booking_fingerprint(rec), [])
        verdict = outcome(rec, reports.get(key, []), links.get(rec.pk, []), native=row['native'])
        if verdict == 'missed' or rec.status == 'missed':
            row['block'] = MISSED
        # No LMS attendance report is not a missed meeting. A matched source
        # can still establish attendance, but never override a learner absence.
        elif verdict != 'attended' and not (verdict == 'pending' and row.get('learner_attended') is True):
            row['block'] = row['block'] or 'Check attendance'


def inventory(session_id=None, *, since=None):
    excluded = {r['learner_key'] for r in excluded_profiles()}
    # Match before filtering so duplicate bookings/meetings remain ambiguous.
    rows = [r for r in _occurrences(session_id, since=since)
            if r.get('learner_key') not in excluded and (r.get('lms') or {}).get('learner_key') not in excluded]
    apply_attendance(rows)
    yield from rows


def _occurrences(session_id, *, since=None):
    now = datetime.now(UK)
    today = now.date()
    local_id = session_id and session_id.startswith('lms-')
    if session_id and not local_id:
        query = OCCURRENCES.replace('/* detail */', DETAIL_FIELDS)
        records = external('sessions', query + RELATED + ORDER, [session_id])
        keys = [r['booking'] for r in records if r['booking']]
        if not keys:
            return
        booking_rows = lms(BOOKINGS + ' AND e.id::text=ANY(%s)', [today, keys])
        reports = []
    else:
        booking_rows = lms(BOOKINGS, [today])
        reports = lms(LMS_REPORTS, [datetime.combine(START,datetime.min.time(),UK), now])
        if since is None:
            records = external('sessions', OCCURRENCES + ORDER)
        else:
            cutoff = datetime.combine(since, datetime.min.time(), UK)
            local_keys = {r['booking'] for r in reports if r['begins'] >= cutoff}
            events = [b['graph_event_id'] for b in booking_rows if b['booking'] in local_keys]
            records = external('sessions', RECENT_OCCURRENCES, [cutoff, cutoff, events])
    # Lookup keys and scope flags must not invalidate existing report versions.
    keys_by_booking = {r['booking']: r.pop('event_key') for r in booking_rows}
    call_keys = {r['booking']: (r.pop('call_learner', None), r.pop('call_review', None))
                 for r in booking_rows}
    native = {r['booking'] for r in booking_rows if r.pop('native',False)}
    bookings = {r['booking']: r for r in booking_rows}
    if len({r['id'] for r in records}) != len(records):
        raise ValueError('Duplicate session')
    meetings = Counter(r['meeting_id'] for r in records)
    events = {(r['event_id'],r['owner']) for r in records}
    counts = Counter(r['booking'] for r in reports)
    by_booking = {r['booking']:r for r in reports if counts[r['booking']] == 1}
    links = Counter(r['booking'] for r in records if matched(r, bookings.get(r['booking'])))
    used = set()
    for r in records:
        if session_id and not local_id and r['id'] != session_id:
            continue
        day = r['actual_start_at'].astimezone(UK).date()
        if day > today:
            continue
        b = bookings.get(r['booking'])
        if not matched(r, b) or links[r['booking']] != 1:
            b = None
        if b:
            used.add(b['booking'])
        if local_id or (since is not None and day < since):
            continue
        r['lms'] = b
        if b:
            r['call_learner'], r['call_review'] = call_keys[b['booking']]
        r['event_key'] = keys_by_booking.get(r['booking'])
        r['uniqueMeeting'] = meetings[r['meeting_id']] == 1
        r['date'] = day
        r['kind'] = KINDS[r['component_type']]
        r['ended'] = ended(r, now)
        r['native'] = bool(b and b['booking'] in native)
        r['sourceVersion'] = digest([r['id'], r['meeting_id'], r['latest'], r['n'], r['synced'],
                                     r['begins'],r['ends'],r['attendance_count'],r['attendance_ref'],
                                     r['actual_start_at'], r['actual_end_at'], r['planned_date'], b])
        r['block'] = (
            'Before October' if day < START else
            'Verify LMS booking' if not b else
            'Verify occurrence' if meetings[r['meeting_id']] != 1 else
            'Check programme' if not b['enrolment_id'] or not b['ksb_profile_source_id']
            or b['instance_programme'] not in (None, b['programme_id']) else
            'Check transcript' if r['n'] != 1 or not r['synced'] else
            'Check timing' if r['attendance_count'] != 1 or not r['begins'] or not r['ends']
            or r['ends']<=r['begins'] or r['begins'].astimezone(UK).date()!=day
            or not r['actual_end_at'] or r['actual_end_at'] <= r['actual_start_at']
            or r['begins']>=r['actual_end_at'] or r['ends']<=r['actual_start_at']
            or (r['kind']=='PR' and not b['target_date']) else '')
        yield r
    if session_id and not local_id:
        return
    # Only create a local row when a unique LMS report establishes a separate
    # occurrence. A missed meeting or an unresolved join cannot add a session.
    for key, b in bookings.items():
        if key not in used and b['scheduled_date'] >= START:
            report = by_booking.get(key)
            if report and (b['graph_event_id'], b['owner']) not in events:
                if since is not None and report['begins'].astimezone(UK).date() < since:
                    continue
                occurrence = local_occurrence(b, report)
                occurrence['call_learner'], occurrence['call_review'] = call_keys[key]
                occurrence['event_key'] = keys_by_booking[key]
                if not local_id or occurrence['id'] == session_id:
                    yield occurrence
                continue
            if local_id or since is not None:
                continue
            yield {'unlinked': True, 'lms': b, 'date': b['scheduled_date'],
                   'kind': 'PR' if b['event_type']=='progress-review' else 'MCM'}
