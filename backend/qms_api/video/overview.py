"""New Era only. No identifiers or media leave this aggregate endpoint."""
from datetime import datetime
from zoneinfo import ZoneInfo
from .moments import PR_MCM_START_DAY as START_DAY

UK = ZoneInfo('Europe/London')
SUMMARY = """
with period as (select %s::date first_day,%s::date last_day),
sessions as materialized (
 select s.id,s.component_type,s.learner_id,s.matching_state,s.has_transcript,s.meeting_id
 from public.all_sessions_cache s cross join period
 where s.superseded_by_id is null and component_type in ('progress_review','monthly_coaching') and
  (s.actual_start_at at time zone 'Europe/London')::date between first_day and last_day
  and s.actual_end_at > s.actual_start_at and s.actual_end_at <= now()
), attendance as materialized (
 select distinct a.meeting_id from public.attendance_reports a cross join period
 where a.status='synced' and a.meeting_end_at>a.meeting_start_at and a.meeting_end_at<=now()
 and (a.meeting_start_at at time zone 'Europe/London')::date between first_day and last_day
), pairs as materialized (
 select distinct t.meeting_id
 from (select meeting_id from sessions union select meeting_id from attendance) scope
 join public.meeting_transcripts t on t.meeting_id=scope.meeting_id and t.status='synced'
 join public.meeting_recordings r on r.meeting_id=t.meeting_id and r.status='synced'
    and r.metadata->>'contentCorrelationId'=nullif(t.metadata->>'contentCorrelationId','')
 join kbc_quality_media.transcripts v on v.id=t.id::text and v.artifact_id=t.transcript_id
    and v.correlation_id=r.metadata->>'contentCorrelationId' and v.date_mismatch is false
), totals as (
 select k.kind,
 count(s.id) held,
 count(s.id) filter(where matching_state='matched') matched,
 count(s.id) filter(where matching_state='unmatched') unmatched,
 count(s.id) filter(where matching_state='matched' and has_transcript) transcripts,
 count(p.meeting_id) paired
 from (values ('progress_review'),('monthly_coaching')) k(kind)
 left join sessions s on s.component_type=k.kind
 left join pairs p on p.meeting_id=s.meeting_id group by k.kind
), unlinked as (
 select a.meeting_id from attendance a where not exists(
 select 1 from public.all_sessions_cache s where s.meeting_id=a.meeting_id
 and s.superseded_by_id is null and s.matching_state='matched'
 and s.component_type in ('progress_review','monthly_coaching'))
)
select totals.*,
 (select count(distinct learner_id) from sessions) held_learners,
 (select count(distinct learner_id) from sessions where matching_state='matched') matched_learners,
 (select count(*) from unlinked) unlinked,
 (select count(*) from unlinked join pairs using(meeting_id)) unlinked_pairs
from totals order by kind desc"""


def overview():
    from .sources import reader
    from .reports import authorised_rows
    today = datetime.now(UK).date()
    with reader('sessions') as db:
        rows = db.execute(SUMMARY,(START_DAY,today)).fetchall()
        reports = authorised_rows(db)
    for row in rows:
        count = sum(r['component_type'] == row['kind'] for r in reports)
        row.update(reports=count, matched_reports=count, planned=None, earlier=0)
    shared = ('unlinked','unlinked_pairs','held_learners','matched_learners')
    return dict(start=START_DAY,end=today,unlinked=rows[0]['unlinked'],pairs=rows[0]['unlinked_pairs'],
                learners=rows[0]['held_learners'],matchedLearners=rows[0]['matched_learners'],
                groups=[{k:v for k,v in row.items() if k not in shared} for row in rows])
