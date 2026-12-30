"""Read-only projections. Database IDs, URLs and storage identifiers stay server-side."""
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
import os
from zoneinfo import ZoneInfo

import psycopg
from psycopg.rows import dict_row
from django.conf import settings
from django.utils import timezone

from .core import Blocked, Part, digest, ms, require, valid_cues, webvtt
from .moments import PR_MCM_START_DAY, START_DAY

UK = ZoneInfo('Europe/London')
TARGET = {
    'live': ('KBCDATABASE', 'AiTeamKBC', 'br-hidden-bread-abqbffuz'),
    'sessions': ('KBC_QUALITY_TRANSCRIPTS_URL', 'neondb', 'br-frosty-king-awd7q0t0'),
    'site': ('KBC_ENROL_DATABASE_URL', 'kbc_career_service', 'br-delicate-night-b2oqm438'),
}


@contextmanager
def reader(kind):
    require(kind=='sessions' or getattr(settings,'VIDEO_ALL_SOURCES',False),'new_era_only',403)
    name, dbname, branch = TARGET[kind]
    url = os.getenv(name)
    if not url and kind == 'sessions':
        from coach_api.recordings_saved_evidence import source_dsn
        url = os.getenv('KBC_NEWERA_DATABASE_URL') or source_dsn()
    require(url, 'source_unavailable', 503)
    url = url.strip().removeprefix('psql ').strip().strip('"').strip("'")
    with psycopg.connect(url, dbname=dbname, row_factory=dict_row, autocommit=True,
                         connect_timeout=10) as db, db.transaction():
        db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
        db.execute("SET LOCAL statement_timeout='15s'")
        row = db.execute("select current_database() db,current_setting('neon.branch_id',true) branch").fetchone()
        require(row == dict(db=dbname, branch=branch), 'source_unavailable', 503)
        yield db


EXISTING = """
with assets as (select a.*,count(*) over(partition by clip_key) nk,
 count(*) over(partition by clip_drive_id,clip_item_id) nf from public.qa_positive_clip_assets a)
select a.clip_key,a.session_id,a.trim_status,a.trim_start_seconds,a.trim_end_seconds,
 a.source_recording_drive_id,a.source_recording_item_id,a.clip_drive_id,a.clip_item_id,
 a.nk,a.nf,a.updated_at,q.subject title,q.date as "day",q.recording_drive_id,q.recording_item_id,
 p.pipeline_status, (select string_agg(distinct j.status::text,', ' order by j.status::text)
 from public.qa_media_jobs j where j.session_id=a.session_id and j.clip_key=a.clip_key) jobs
from assets a join public.qa_doctors_sessions q using(session_id)
left join public.qa_positive_clip_pipeline_status p using(session_id)
where q.date >= %s"""

LIVE = """
select d.lecture_id,d.document_id,d.selection_id,d.combined_id,d.source_fingerprint,
 d.source_content_sha256,d.cue_count,d.parse_status,d.malformed_block_count,d.updated_at,
 s.selection_status,s.selected_part_count,s.combined_content_sha256,c.content_sha256,
 c.source_fingerprint as combined_fingerprint,l.status,l.legacy_session_id,l.written_at,
 l.recording_drive_id,l.recording_item_id,q.recording_drive_id parent_drive,
 q.recording_item_id parent_item,q.subject title,q.date as "day",
 (select jsonb_agg(jsonb_build_array(p.part_index,p.source_drive_id,p.source_item_id)
                    order by p.part_index,p.recording_part_id)
  from public.lecture_recording_parts p where p.lecture_id=d.lecture_id
  and p.selection_id=d.selection_id) part_ids,
 count(*) over(partition by d.document_id) matches
from public.lecture_sessions ls join public.lecture_transcript_documents d using(lecture_id)
 join public.lecture_transcript_selections s using(lecture_id,selection_id)
 join public.lecture_combined_transcripts c on c.lecture_id=d.lecture_id and c.selection_id=d.selection_id
 and c.combined_id=d.combined_id
 left join public.lecture_recording_links l on l.lecture_id=d.lecture_id and l.status='WRITTEN'
 left join public.qa_doctors_sessions q on q.session_id=l.legacy_session_id
 where q.date >= %s"""

SESSION_SELECT = """
with recordings as (select r.recording_id,r.meeting_id,r.metadata,r.status,r.updated_at,
 count(*) over(partition by recording_id) copies,
 count(*) over(partition by meeting_id,metadata->>'contentCorrelationId') matches
 from public.meeting_recordings r),
 transcripts as (select t.id,t.meeting_id,t.metadata,t.status,t.transcript_id,t.updated_at,
 count(*) over(partition by meeting_id,metadata->>'contentCorrelationId') versions
 from public.meeting_transcripts t)
select v.id,v.artifact_id,v.updated_at,v.title,v.scheduled_at,v.recorded_at,v.duration_seconds,
 v.correlation_id,v.date_mismatch,t.meeting_id,t.transcript_id,t.status,t.updated_at transcript_updated,
 r.recording_id,r.copies,r.matches,r.status recording_status,r.updated_at recording_updated,t.versions,
 r.metadata->>'createdDateTime' start,r.metadata->>'endDateTime' finish,
 m.online_meeting_id,m.artifact_owner_user_id,m.is_cancelled,m.start_at,
 s.component_type,s.id sid,s.learner_id,s.actual_start_at,s.actual_end_at,s.updated_at session_updated,
 0 AS reports
from kbc_quality_media.transcripts v join transcripts t on t.id::text=v.id
 join public.meetings m on m.id=t.meeting_id
 join public.all_sessions_cache s on s.meeting_id=m.id and s.component_type in ('monthly_coaching','progress_review')
 and s.superseded_by_id is null and s.matching_state='matched'
 left join recordings r on r.meeting_id=t.meeting_id
 and nullif(t.metadata->>'contentCorrelationId','')=r.metadata->>'contentCorrelationId'
 and v.correlation_id=r.metadata->>'contentCorrelationId'
"""
SESSIONS = SESSION_SELECT + " where (s.actual_start_at at time zone 'Europe/London')::date >= %s"


@dataclass
class Source:
    kind: str
    key: str
    original: str
    title: str
    day: str
    version: str
    state: str = 'unverified'
    progress: str = ''
    parts: list = field(default_factory=list)
    cues: list = field(default_factory=list)
    suggestions: list = field(default_factory=list)
    story: str = ''
    category: str = 'live'
    session: str = ''

    def summary(self):
        return dict(key=self.key, kind=self.kind, title=self.title, date=self.day,
                    state=self.state, progress=self.progress)


def identity(kind, r):
    if kind == 'existing':
        return (r['session_id'], r['clip_key'], r['clip_drive_id'], r['clip_item_id'])
    if kind == 'live':
        return (r['lecture_id'], r['document_id'], r['selection_id'])
    return (r['component_type'], r['sid'], r['learner_id'], r['meeting_id'], r['id'], r['artifact_id'])


def candidate(kind, r):
    ids = identity(kind, r)
    key = digest(kind, ids)
    if kind == 'sessions':
        origin = (r['recording_id'], r['online_meeting_id'], r['artifact_owner_user_id'], r['correlation_id'])
        prefix = 'PR' if r['component_type']=='progress_review' else 'MCM'
        title = f"{prefix} · {r['title'] or 'Meeting'} · {key[:8]}"
        day = r['actual_start_at'].astimezone(UK).date() if r['actual_start_at'] else ''
    else:
        origin = (r['recording_drive_id'],r['recording_item_id'])
        title, day = r['title'] or 'Live teaching', r['day']
    original = digest(key,origin,r.get('part_ids'),r.get('source_fingerprint'),day)
    item = Source(kind,key,original,title,str(day or '')[:10],
                  digest({k:v for k,v in r.items() if k not in ('reports','jobs','pipeline_status')}))
    try:
        require(all(ids) and all(origin),'missing')
        if kind == 'existing':
            item.progress = ' · '.join(str(x) for x in (r['trim_status'],r['pipeline_status'],r['jobs']) if x)
            require(r['nk']==r['nf']==1,'ambiguous')
            require(r['trim_status']=='completed' and origin==(r['source_recording_drive_id'],r['source_recording_item_id']))
            length = ms(r['trim_end_seconds'])-ms(r['trim_start_seconds'])
            require(length>0,'invalid_timing')
            item.parts = [Part(0,length,('drive',*ids[2:]),item.version)]
        elif kind == 'live':
            require(r['matches']==1,'ambiguous')
            require(r['status']=='WRITTEN' and origin==(r['parent_drive'],r['parent_item']))
            require(r['parse_status'] in ('PARSED','PARSED_WITH_WARNINGS') and not r['malformed_block_count']
                    and r['selection_status']=='SELECTED' and r['cue_count'] and r['source_fingerprint']
                    and r['source_fingerprint']==r['combined_fingerprint'] and r['content_sha256']
                    and r['content_sha256']==r['source_content_sha256']==r['combined_content_sha256'])
            require(r['selected_part_count'] and r['selected_part_count']>0)
            if r['selected_part_count']>1:
                ids = r.get('part_ids') or []
                require(len(ids)==r['selected_part_count'] and all(d and i for _,d,i in ids),'ambiguous_part')
            item.parts = [Part(0,0,('drive',*origin),item.version)]
        else:
            item.session = str(r['sid'])
            item.category = prefix
            require(r['copies']==r['matches']==r['versions']==1,'ambiguous')
            require(r['status']==r['recording_status']=='synced' and r['transcript_id']==r['artifact_id']
                    and r['is_cancelled'] is False and r['date_mismatch'] is False)
            start, end = (datetime.fromisoformat(r[k]) for k in ('start','finish'))
            recorded = r['recorded_at']
            if isinstance(recorded,str):
                recorded = datetime.fromisoformat(recorded)
            require(all(x and x.tzinfo and str(x.astimezone(UK).date())==item.day for x in
                        (start,recorded,r['start_at'],r['scheduled_at'],r['actual_start_at']))
                    and r['actual_end_at'] and start<r['actual_end_at'] and end>r['actual_start_at'], 'wrong_date')
            length = ms((end-start).total_seconds())
            require(length and (not r['duration_seconds'] or ms(r['duration_seconds'])<=length+2000),'invalid_timing')
            item.parts = [Part(0,length,('meeting',origin[2],origin[1],origin[0]),item.version)]
            item.progress = 'AI report available' if r['reports'] else 'Manual selection'
        item.state = 'matched'
    except Blocked as exc:
        item.state = exc.code
    except (ValueError,TypeError,AttributeError):
        item.state = 'invalid_timing'
    return item


def load_text(db, item, r):
    if item.kind == 'sessions':
        text = db.execute('select content from kbc_quality_media.transcripts where id=%s and artifact_id=%s',
                          (r['id'],r['artifact_id'])).fetchall()
        require(len(text)==1,'ambiguous')
        item.cues = webvtt(text[0]['content'])
    if item.kind != 'live':
        return
    doc = (r['document_id'],)
    item.cues = valid_cues(db.execute("""
      select cue_index as index,start_ms as start,end_ms as "end",
       speaker_label_raw as speaker,text from public.lecture_transcript_cues
      where document_id=%s order by cue_index""",doc).fetchall())
    require(len(item.cues)==r['cue_count'],'missing_captions')
    parts = db.execute("""
      select p.part_index,p.recording_part_id,p.canonical_offset_ms,p.media_duration_seconds,
        p.source_drive_id,p.source_item_id,p.media_start_time_seconds,p.updated_at,
        q.recording_drive_id,q.recording_item_id
      from public.lecture_recording_parts p left join public.qa_doctors_sessions q on q.session_id=p.legacy_session_id
      where p.lecture_id=%s and p.selection_id=%s order by p.part_index""",
      (r['lecture_id'],r['selection_id'])).fetchall()
    if r['selected_part_count']>1:
        require(len(parts)==r['selected_part_count'],'ambiguous_part')
        verified = []
        for p in parts:
            pair = p['source_drive_id'],p['source_item_id']
            off = p['canonical_offset_ms']
            require(all(pair) and ms(p['media_duration_seconds'])>0
                    and pair==(p['recording_drive_id'],p['recording_item_id'])
                    and type(off) is int and off>=0 and ms(p['media_start_time_seconds'])==0
                    and (not verified or off>=verified[-1].offset+verified[-1].duration),'ambiguous_part')
            verified.append(Part(off,ms(p['media_duration_seconds']),('drive',*pair),digest(p)))
        require(item.parts[0].media in [p.media for p in verified]
                and len({p.media for p in verified})==len(parts),'ambiguous_part')
        item.parts = verified
    item.suggestions = db.execute("""
      select distinct c.start_ms as start,c.end_ms as "end" from public.lecture_qa_evaluations e
       join public.lecture_qa_evidence_clips c using(evaluation_id)
      where e.document_id=%s and e.selection_id=%s and e.lecture_id=%s and c.validation_status='VALID'
       and c.start_ms>=0 and c.end_ms>c.start_ms order by 1,2""",
       (*doc,r['selection_id'],r['lecture_id'])).fetchall()


def grant_for(actor,key):
    from .models import Grant
    g = Grant.objects.filter(actor=actor,source=key,expires__gt=timezone.now()).first()
    require(g and g.evidence.strip(),'inaccessible',403)
    return g


def inventory(kind,actor=None,key=None):
    from .models import Grant
    require(kind=='sessions' or settings.VIDEO_ALL_SOURCES,'new_era_only',403)
    if kind in ('testimonials','library'):
        from .site import archive
        yield from archive(kind,actor,key)
        return
    require(kind in ('existing','live','sessions'),'invalid_source',400)
    grants = None
    if actor:
        grants = {g.source:g for g in Grant.objects.filter(actor=actor,expires__gt=timezone.now()) if g.evidence.strip()}
        require(grants and (not key or key in grants),'inaccessible',403)
    with reader('sessions' if kind=='sessions' else 'live') as db:
        since = PR_MCM_START_DAY if kind == 'sessions' else START_DAY
        records = db.execute(dict(existing=EXISTING,live=LIVE,sessions=SESSIONS)[kind],(since,)).fetchall()
        if kind == 'sessions':
            from .reports import authorised_rows
            current = {r['sid'] for r in authorised_rows(db)}
            for record in records:
                record['reports'] = int(record['sid'] in current)
        for r in records:
            k = digest(kind,identity(kind,r))
            if (key and key!=k) or (grants is not None and k not in grants):
                continue
            item = candidate(kind,r)
            if grants is not None and grants[k].original!=item.original:
                continue
            if key and actor:
                require(item.state=='matched',item.state)
                load_text(db,item,r)
            yield item


def resolve(kind,actor,key,version=None):
    from .media import verify
    require(actor and key,'inaccessible',403)
    g = grant_for(actor,key)
    rows = list(inventory(kind,actor,key))
    require(rows,'inaccessible',403)
    require(len(rows)==1,'ambiguous')
    item = rows[0]
    require(item.original==g.original,'inaccessible',403)
    item.parts = [verify(p) for p in item.parts]
    require(item.parts,'missing')
    require(all(a.offset+a.duration<=b.offset for a,b in zip(item.parts,item.parts[1:])),'ambiguous_part')
    if item.cues:
        require(max(c['end'] for c in item.cues)<=item.parts[-1].offset+item.parts[-1].duration+2000,
                'invalid_timing')
    item.version = digest(item.version,item.cues,item.parts)
    require(version is None or item.version==version,'source_changed')
    item.state = 'verified'
    current = grant_for(actor,key)
    require(current.original==item.original,'inaccessible',403)
    return item,current
