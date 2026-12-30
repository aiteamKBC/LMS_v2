"""Current Quality Hub assessments for New Era sessions held in the UK date window."""
from datetime import datetime
import re

from ..hub_sources import excluded_profiles
from ..hub_team import current_reports, transcript_clock
from .core import Blocked, digest, require
from .moments import passages
from .overview import UK, START_DAY
from .sources import reader


# The report belongs to the matched session, never to all attendees in a meeting.
# Reapply the same source, exclusion and occurrence checks on every detail read.
REPORTS = """
select s.id sid, s.meeting_id, s.component_type, s.learner_name, s.coach_name,
       lr.learner_lms_id::text learner_key, lower(trim(s.learner_email)) email,
       s.planned_date::date planned,
       (s.actual_start_at at time zone 'Europe/London')::date actual,
       encode(sha256(convert_to(concat_ws('|','new-era',s.id,s.learner_id,s.meeting_id,'current'),'UTF8')),'hex') ref,
       count(*) over(partition by s.id) copies
       /* detail */
from public.all_sessions_cache s
join public.lms_reviews lr on lr.id=s.lms_review_id
join public.meetings m on m.id=s.meeting_id
where s.superseded_by_id is null and s.matching_state='matched'
  and s.component_type in ('progress_review','monthly_coaching')
  and (s.actual_start_at at time zone 'Europe/London')::date between %s::date and %s::date
  and s.actual_end_at > s.actual_start_at and s.actual_end_at <= now()
  and s.learner_id is not null and lr.learner_lms_id is not null
  and s.learner_attended is true and m.is_cancelled is false
  and not exists (select 1 from public.all_sessions_cache other
                  where other.meeting_id=s.meeting_id and other.id<>s.id
                    and other.superseded_by_id is null and other.matching_state='matched')
"""


def text(value):
    if isinstance(value,str):
        return value.strip()
    return str(value) if type(value) in (int,float) else ''


def quotations(item):
    for e in item.get('evidence', []):
        words = text(e.get('text'))
        if not words:
            continue
        line = ' · '.join(x for x in (text(e.get('timestamp')), text(e.get('speaker')), words) if x)
        yield line, words if e.get('timestamp') and re.fullmatch(r'C\d+', e.get('id', '')) else ''


def content(answers):
    criteria = []
    for item in answers:
        quotes = list(quotations(item))
        criteria.append(dict(name=item['label'], rating=item['rag'], score=text(item.get('score')),
                             result=item['explanation'], notes=' '.join(item.get('limitations', [])),
                             evidence=[line for line, _ in quotes],
                             quoteKeys=[digest('criterion', line, quote) if quote else None for line, quote in quotes]))
    return dict(summary='', judgement='', strengths=[], actions=[], criteria=criteria)


TRANSCRIPT = """
select t.meeting_id, t.status, v.artifact_id=t.transcript_id as exact, v.date_mismatch,
       t.id::text ref, t.updated_at, v.correlation_id,
       v.recorded_at, v.content
from public.meeting_transcripts t
left join kbc_quality_media.transcripts v on v.id=t.id::text
where t.meeting_id=any(%s)
"""


def report_moments(row,matches):
    unavailable=dict(key=row['ref'],state='unverified',items=[])
    if len(matches)!=1:
        return unavailable
    source=matches[0]
    recorded=source['recorded_at']
    try:
        if isinstance(recorded,str):
            recorded=datetime.fromisoformat(recorded)
        if (source['status']!='synced' or source['exact'] is not True
                or source['date_mismatch'] is not False or not isinstance(recorded,datetime)
                or not recorded.tzinfo or recorded.astimezone(UK).date()!=row['actual']
                or not isinstance(source['content'],str)):
            return unavailable
        items=passages(source['content'],row['learner_name'])
    except (Blocked,ValueError):
        return unavailable
    for item in items:
        # Display tags can change without moving the underlying excerpt.
        item['quoteKey']=digest('moment',{k:v for k,v in item.items() if k!='categories'})
    return dict(key=row['ref'],state='ready',items=items)


def matched_passages(db,rows):
    for pos in range(0,len(rows),24):
        batch=rows[pos:pos+24]
        by_meeting={row['meeting_id']:[] for row in batch}
        for source in db.execute(TRANSCRIPT,(list(by_meeting),)).fetchall():
            by_meeting[source['meeting_id']].append(source)
        for row in batch:
            yield report_moments(row,by_meeting[row['meeting_id']])


def authorised_rows(db,key=None,*,moments=False,counts=False,playback=False,session_id=None):
    query=REPORTS
    params=[START_DAY,datetime.now(UK).date()]
    if moments:
        require(key,'invalid_report',400)
    if playback:
        require(key,'invalid_report',400)
        query=query.replace('/* detail */',', m.coach_email,m.event_id,m.start_at,m.end_at')
    if key is not None:
        require(re.fullmatch('[0-9a-f]{64}',key),'invalid_report',400)
        params.append(key)
    query='select * from ('+query+') r where copies=1'
    if session_id is not None:
        query+=' and sid=%s'
        params.append(session_id)
    query+= ' and ref=%s' if key is not None else ' order by actual desc, ref'
    # Existing Hub exclusions are access controls. Failure must block the read.
    excluded=excluded_profiles()
    denied={x['learner_key'] for x in excluded}
    emails={x['email'] for x in excluded if x['email']}
    rows=db.execute(query,params).fetchall()
    rows=[r for r in rows if r['learner_key'] not in denied and r['email'] not in emails]
    verified = current_reports(rows) if session_id is None else current_reports(rows, session_id=session_id)
    rows = [dict(r, report=verified[str(r['sid'])]) for r in rows if str(r['sid']) in verified]
    if key is not None:
        require(len(rows)==1 and rows[0]['ref']==key,'missing',404)
    return rows


def team_moments(session_id):
    """Use the same current report and complete passages as Video Evidence."""
    unavailable = dict(sessionId=session_id, state='unverified', items=[])
    if session_id.startswith('lms-'):
        return unavailable
    with reader('sessions') as db:
        rows = authorised_rows(db, session_id=session_id)
        if len(rows) != 1 or str(rows[0]['sid']) != session_id:
            return unavailable
        row = rows[0]
        sources = db.execute(TRANSCRIPT, ([row['meeting_id']],)).fetchall()
        result = report_moments(row, sources)
        if result['state'] != 'ready':
            return unavailable
        source = sources[0]
        return dict(sessionId=session_id, state='ready', items=result['items'],
                    clockKey=transcript_clock(session_id, source['ref'], source['updated_at'], source['correlation_id']))


def saved_reports(key=None,*,moments=False,counts=False,include_clips=False):
    with reader('sessions') as db:
        rows=authorised_rows(db,key,moments=moments,counts=counts)
        if moments:
            return next(matched_passages(db,rows))
        if counts:
            result={'counts':{}}
            if include_clips:
                result['clips']={}
            for r in matched_passages(db,rows):
                ready=r['state']=='ready'
                result['counts'][r['key']]=len(r['items']) if ready else None
                if include_clips and ready:
                    result['clips'][r['key']]=r['items']
            return result
    results=[]
    for row in rows:
        record=dict(key=row['ref'],kind='PR' if row['component_type']=='progress_review' else 'MCM',
                    learner=row['learner_name'] or 'Learner unavailable',coach=row['coach_name'] or 'Unavailable',
                    planned=row['planned'],actual=row['actual'],rating='',
                    score='',count=len(row['report']))
        if key is not None:
            record.update(content(row['report']))
        results.append(record)
    if key is None:
        return dict(rows=results)
    return results[0]
