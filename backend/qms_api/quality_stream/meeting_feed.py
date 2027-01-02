"""Read-only staff meeting inventory. No audio, transcript body, student names or playback grants."""
from datetime import datetime, timezone
import re

from django.db import connections, DatabaseError
from django.http import JsonResponse
from django.utils.crypto import salted_hmac
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET
import psycopg

from login.permissions import require_access

# Calls can belong to several calendars and recordings can have several parts.
# Video readiness is based on exact saved associations, never the display title.
# Exclude cross-posted teaching calls from coaching, including retired copies.
FEED = """
WITH excluded AS (
 SELECT l.id FROM public.qms_hub_learner_exclusion x
 JOIN "Learner".learners l ON l.uuid=x.learner_uuid
), blocked AS MATERIALIZED (
 SELECT e.id,e.graph_event_id,lower(trim(e.owner_email)) AS owner
 FROM "Learner".coach_calendar_event e
 LEFT JOIN excluded x ON e.learner_id=x.id
 WHERE x.id IS NOT NULL OR lower(trim(e.status)) IN ('cancelled','canceled')
), denied_calls AS (
 -- Deny the entire call even when an imported copy has no calendar FK
 -- or a booking was renamed after the original capture.
 SELECT a.call_id FROM "Coach".coach_meeting_artifacts a
 JOIN blocked b ON b.id=a.calendar_event_id
 UNION
 SELECT a.call_id FROM "Coach".coach_meeting_artifacts a
 JOIN blocked b ON b.graph_event_id=a.graph_event_id AND b.owner=lower(trim(a.owner_email))
 WHERE nullif(trim(b.graph_event_id),'') IS NOT NULL AND b.owner<>''
), source_video AS MATERIALIZED (
 SELECT i.target_kind, i.video_id::text AS video,
        s.owner_email, s.event_key, s.graph_artifact_id, s.occurrence_id, s.artifact_id,
        s.captions_state='ready' AS captions
 FROM public.curriculum_video_import i
 CROSS JOIN LATERAL jsonb_to_record(i.scope) AS s(
    owner_email text, event_key text, graph_artifact_id text, occurrence_id text,
    artifact_id text, captions_state text, playback_verified_video_id text)
 WHERE i.status='ready' AND nullif(i.video_id::text,'') IS NOT NULL
 AND ((i.library_id='822010' AND i.target_kind='coach_recording'
        AND i.video_id::text=s.playback_verified_video_id)
   OR (i.library_id='798153' AND i.target_kind='live_session'))
), owners AS (
 SELECT lower(trim(scope->>'owner_email')) AS owner, min(title) AS label
 FROM public.curriculum_video_import
 WHERE library_id='822010' AND target_kind='coach_collection' AND status='ready'
 GROUP BY 1 HAVING count(distinct title)=1
), staff AS (
 SELECT a.call_id AS ref, min(a.created_datetime) AS begins, max(a.end_datetime) AS ends,
    CASE WHEN count(distinct coalesce(o.label,e.owner_name))=1 THEN min(coalesce(o.label,e.owner_name)) END AS label,
    CASE WHEN count(distinct e.event_type)=1 THEN min(e.event_type) END AS kind,
    bool_or(a.artifact_type='recording') AS recorded,
    bool_or(a.artifact_type='transcript') AS transcript,
    coalesce(bool_or(v.captions),false) AS captions,
    count(distinct v.video)::integer AS videos
 FROM "Coach".coach_meeting_artifacts a
 LEFT JOIN "Learner".coach_calendar_event e ON e.id=a.calendar_event_id
  AND e.event_key=a.event_key AND e.graph_event_id=a.graph_event_id
  AND lower(trim(e.owner_email))=lower(trim(a.owner_email))
 LEFT JOIN owners o ON o.owner=lower(trim(a.owner_email))
 LEFT JOIN source_video v ON v.target_kind='coach_recording' AND a.artifact_type='recording'
  AND v.graph_artifact_id=a.graph_artifact_id AND v.event_key=a.event_key AND v.owner_email=a.owner_email
 WHERE a.artifact_type IN ('recording','transcript') AND nullif(trim(a.call_id),'') IS NOT NULL
   AND NOT EXISTS (SELECT 1 FROM denied_calls d WHERE d.call_id=a.call_id)
   AND NOT EXISTS (SELECT 1 FROM curriculum.live_session_artifacts teach WHERE teach.call_id=a.call_id)
 GROUP BY a.call_id
 HAVING (count(v.video)>0 OR bool_or(e.event_type IN ('mcr','progress-review','first-session','catch-up')))
    AND min(a.created_datetime) IS NOT NULL AND max(a.end_datetime) > min(a.created_datetime)
    AND max(a.end_datetime)<=CURRENT_TIMESTAMP
), teaching AS (
 SELECT a.id,a.occurrence_id,a.graph_artifact_id,a.artifact_type
 FROM curriculum.live_session_artifacts a
 WHERE a.artifact_type IN ('recording','transcript')
   AND NOT coalesce((a.metadata #> '{lmsRetainedDuplicate,version}')='1'::jsonb
      AND nullif(a.metadata #>> '{lmsRetainedDuplicate,targetOccurrenceId}','')<>a.occurrence_id::text,false)
   AND NOT coalesce(a.metadata->'lmsHiddenFromLearners'='true'::jsonb,false)
   AND NOT coalesce(a.metadata #>> '{lmsBunnyRecording,state}'='excluded'
       AND a.metadata #>> '{lmsBunnyRecording,teachingExclusion}' IN ('before_verified_teaching','cancellation_notice'),false)
), taught AS (
 SELECT o.id::text AS ref, o.actual_start AT TIME ZONE 'UTC' AS begins, o.actual_end AT TIME ZONE 'UTC' AS ends,
        l.module_title AS label, o.session_number::text AS kind,
        coalesce(bool_or(a.artifact_type='recording'), false) AS recorded,
        coalesce(bool_or(a.artifact_type='transcript'),false) AS transcript, false AS captions,
        count(distinct v.video)::integer AS videos
 FROM curriculum.live_session_occurrences o
 JOIN curriculum.live_sessions l ON l.id=o.live_session_id
 LEFT JOIN teaching a ON a.occurrence_id=o.id
 LEFT JOIN source_video v ON a.artifact_type='recording' AND v.target_kind='live_session'
   AND v.occurrence_id=o.id::text AND v.artifact_id=a.id::text AND v.graph_artifact_id=a.graph_artifact_id
 WHERE o.status='completed' AND l.free_course_ref IS NULL AND o.actual_end>o.actual_start
   AND o.actual_end<=(CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
 GROUP BY o.id,o.actual_start,o.actual_end,l.module_title,o.session_number
), meetings AS (
 SELECT 'coaching' AS source, * FROM staff
 UNION ALL
 SELECT 'live' AS source, * FROM taught
)
"""
TITLES = {'mcr':'Monthly coaching', 'progress-review':'Progress review',
          'catch-up':'Catch-up', 'first-session':'First session'}
MAX_ROWS = 5000


def query(db, start, finish):
    # Day boundaries are evaluated in London, including DST changes.
    return db.execute(FEED + """
        SELECT source,ref,begins,ends,label,kind,recorded,transcript,captions,videos
        FROM meetings
        WHERE (%s::date IS NULL OR begins >= (%s::date::timestamp AT TIME ZONE 'Europe/London'))
          AND (%s::date IS NULL OR begins < ((%s::date+1)::timestamp AT TIME ZONE 'Europe/London'))
        ORDER BY begins DESC,source,ref LIMIT %s
    """, (start,start,finish,finish,MAX_ROWS+1)).fetchall()


def item(row):
    source,ref,begins,ends,label,kind,recorded,transcript,captions,videos=row
    live=source=='live'
    label=' '.join((label or '').split())
    if not label or re.search(r'@|://|[0-9]{6,}',label):
        label='Live teaching' if live else 'Coaching'
    if live:
        category='Session '+str(kind) if str(kind).isdigit() else 'Live session'
    else:
        category=TITLES.get(kind, 'Coaching meeting')
    return dict(id=salted_hmac('quality-meeting-v1',source+'|'+ref,algorithm='sha256').hexdigest()[:24],
                source=source,title=label[:110],category=category,
                start=begins.astimezone(timezone.utc).isoformat(),end=ends.astimezone(timezone.utc).isoformat(),
                recording=bool(recorded),transcript=bool(transcript),captions=bool(captions),
                imported=videos,library=('798153' if live else '822010') if videos else None)


def day(raw):
    if not raw:
        return None
    if not re.fullmatch('[0-9]{4}-[0-9]{2}-[0-9]{2}',raw):
        raise ValueError
    date=datetime.strptime(raw,'%Y-%m-%d').date()
    if not 2000<=date.year<=2100:
        raise ValueError
    return date


@never_cache
@require_GET
@require_access('super-admin')
def meetings(request):
    try:
        if any(key not in ('from','to') or len(vals)!=1 for key,vals in request.GET.lists()):
            raise ValueError
        start,finish=day(request.GET.get('from')),day(request.GET.get('to'))
        if start and finish and start>finish:
            raise ValueError
    except ValueError:
        return JsonResponse({'error':'invalid_period'},status=400)
    try:
        handle = connections['default']
        if handle.vendor!='postgresql' or handle.in_atomic_block or not handle.get_autocommit():
            return JsonResponse({'error':'source_unavailable'},status=503)
        handle.ensure_connection()
        db=handle.connection
        with db.transaction():
            db.execute('SET TRANSACTION READ ONLY')
            db.execute('SET LOCAL search_path=pg_catalog')
            db.execute("SET LOCAL statement_timeout='8s'")
            rows=query(db,start,finish)
        if len(rows)>MAX_ROWS:
            return JsonResponse({'error':'narrow_period'}, status=422)
        return JsonResponse(dict(asOf=datetime.now(timezone.utc).isoformat(), rows=[item(r) for r in rows]))
    except (DatabaseError,psycopg.Error,ValueError,TypeError,OverflowError):
        return JsonResponse({'error':'source_unavailable'},status=503)
