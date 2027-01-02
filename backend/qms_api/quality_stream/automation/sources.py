"""Only approved Coaches collections. No modifications to LMS/Coach source data."""
from contextlib import contextmanager
from datetime import datetime
from hashlib import sha256
from uuid import UUID
import json

from django.db import connections
from .. import schema
from ..intake import check
from ...video.core import webvtt
from ..local_feedback import read_vtt


@contextmanager
def reader(target):
    handle=connections['default']
    check(handle.vendor=='postgresql' and not handle.in_atomic_block and handle.get_autocommit(),'db_state')
    handle.ensure_connection()
    db=handle.connection
    with db.transaction():
        db.execute('SET TRANSACTION READ ONLY')
        db.execute("SET LOCAL search_path=pg_catalog")
        db.execute("SET LOCAL statement_timeout='8s'")
        check(schema.target(db)==target,'wrong_target')
        yield db


def clock(target):
    with reader(target) as db:
        return db.execute("SELECT clock_timestamp()").fetchone()[0]


# A Coaches import alone is never authorisation to process the call. Require
# the current booking to identify one learner, then veto the entire call on
# any conflicting profile, cancellation, exclusion or live-teaching overlap.
# Apply the same predicate at discovery and at every source revalidation.
# coach_api.recordings_calendar_media.calendar_record deliberately stores a
# null calendar FK and a calendar snapshot hash, not a learner booking key.
# Match that adapter only by the exact Graph event and mailbox. A populated
# FK must match the direct booking as well. Never guess from titles or times.
BOOKING = """ JOIN "Learner".coach_calendar_event event
    ON event.graph_event_id=a.graph_event_id AND trim(event.graph_event_id)<>''
    AND lower(trim(event.owner_email))=lower(trim(a.owner_email)) AND trim(event.owner_email)<>''
    AND (a.calendar_event_id IS NULL OR
         (event.id=a.calendar_event_id AND event.event_key=a.event_key))
 JOIN "Learner".learners learner ON learner.id=event.learner_id"""

ELIGIBLE_CALL = """nullif(trim(a.call_id),'') IS NOT NULL
 AND learner.uuid IS NOT NULL
 AND lower(trim(event.status)) NOT IN ('cancelled','canceled','not-scheduled')
 AND NOT EXISTS (
     SELECT 1 FROM "Learner".coach_calendar_event other
     WHERE other.graph_event_id=a.graph_event_id
       AND lower(trim(other.owner_email))=lower(trim(a.owner_email)) AND other.id<>event.id)
 AND NOT EXISTS (
     SELECT 1 FROM curriculum.live_session_artifacts live WHERE live.call_id=a.call_id)
 AND NOT EXISTS (
        SELECT 1 FROM "Coach".coach_meeting_artifacts peer
        JOIN "Learner".coach_calendar_event booking ON booking.id=peer.calendar_event_id
        WHERE peer.call_id=a.call_id
          AND (lower(trim(coalesce(booking.status,''))) IN ('cancelled','canceled')
               OR booking.learner_id<>learner.id))
 AND NOT EXISTS (
        SELECT 1 FROM "Coach".coach_meeting_artifacts peer
        JOIN "Learner".coach_calendar_event booking ON booking.graph_event_id=peer.graph_event_id
            AND lower(trim(booking.owner_email))=lower(trim(peer.owner_email))
        WHERE peer.call_id=a.call_id
          AND (lower(trim(coalesce(booking.status,''))) IN ('cancelled','canceled')
               OR booking.learner_id<>learner.id))
 AND NOT EXISTS (
        SELECT 1 FROM public.qms_hub_learner_exclusion x WHERE x.learner_uuid=learner.uuid)"""


BASE=""" FROM public.curriculum_video_import i
 JOIN "Coach".coach_meeting_artifacts a ON
  a.graph_artifact_id=i.scope->>'graph_artifact_id'
  AND a.event_key=i.scope->>'event_key' AND a.owner_email=i.scope->>'owner_email'
 JOIN "Coach".coaching_recording_job job ON job.key=i.scope->>'evidence_job'
   AND job.context=i.scope->'context' AND job.owner_email=a.owner_email
   AND job.context->>'owner'=a.owner_email AND job.context->>'event'=a.graph_event_id
   AND job.result->'artifacts' @> jsonb_build_array(jsonb_build_object('graph_artifact_id',a.graph_artifact_id))
 """ + BOOKING + """
 WHERE i.library_id::text='822010' AND i.target_kind='coach_recording'
 AND i.status='ready' AND a.artifact_type='recording'
 AND job.context->>'start'=to_char(
     (event.scheduled_date+event.scheduled_time) AT TIME ZONE 'Europe/London' AT TIME ZONE 'UTC',
      'YYYY-MM-DD"T"HH24:MI:SS') || '+00:00'
 AND i.collection_id::text=%s AND a.created_datetime >= %s
 AND i.video_id::text=i.scope->>'playback_verified_video_id'
 AND i.scope->>'captions_state'='ready'
 AND length(i.scope->>'microsoft_captions_vtt')>12
 AND i.scope->'direct_source' IS NOT NULL AND a.end_datetime IS NOT NULL
 AND a.end_datetime>a.created_datetime AND a.end_datetime<=now()
 AND """ + ELIGIBLE_CALL


def list_ready(cfg,cursor):
    # Query metadata only. Revisit earlier keys on the next sweep so delayed
    # captions, backfilled source metadata and reboots cannot strand a session.
    with reader(cfg['target']) as db:
        return db.execute("SELECT DISTINCT i.id::text,i.video_id::text"+BASE+
                " AND i.id::text>%s ORDER BY i.id::text LIMIT 100",
                (cfg['collection'],cfg['since'],cursor)).fetchall()


def get(cfg,source_id,video):
    with reader(cfg['target']) as db:
        rows=db.execute("""SELECT a.created_datetime,a.end_datetime,
           i.scope->>'microsoft_captions_vtt',i.scope->'direct_source',
           event.id::text,learner.uuid::text,a.call_id,a.event_key"""+BASE+
           " AND i.id::text=%s AND i.video_id::text=%s LIMIT 2",
           (cfg['collection'],cfg['since'],source_id,video)).fetchall()
    check(len(rows)==1,'missing_or_ambiguous_recording')
    started,ended,transcript,graph,booking,learner,call,occurrence=rows[0]
    if isinstance(graph,str):
        graph=json.loads(graph)
    check(isinstance(graph,dict) and str(UUID(video))==video and
          0<len(transcript.encode())<=8*1024**2,'source_format')
    graph={k:graph[k] for k in ('drive','item','version','size')}
    check(str(graph['size']).isdigit() and 0<int(graph['size'])<=12*1024**3,'source_size')
    graph['size']=int(graph['size'])
    raw=transcript.encode()
    tx=sha256(raw).hexdigest()
    key=[source_id,video,started.isoformat(),ended.isoformat(),graph,tx,booking,learner,call,occurrence]
    rev=sha256(json.dumps(key,sort_keys=True).encode()).hexdigest()
    return dict(started=started,duration=round((ended-started).total_seconds()*1000),
                data=raw,tx=tx,graph=graph,rev=rev)


def roles(source,coach):
    rows=webvtt(source['data'].decode('utf-8-sig'))
    speakers=set()
    for row in rows:
        name=row.get('speaker') or row['text'].partition(':')[0]
        name=' '.join(name.strip().split())
        check(0<len(name)<=160,'speaker_missing')
        speakers.add(name.casefold())
    check(len(speakers)==2 and coach.casefold() in speakers,'speaker_ambiguity')
    learner=next(iter(speakers-{coach.casefold()}))
    cues=read_vtt(source['data'],learner,coach)
    check(max(c['end'] for c in cues)<=source['duration']+250,'clock_mismatch')
    return learner,cues
