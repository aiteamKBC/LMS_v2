"""Super-admin-only Quality Hub reads. No model invocation or writes on page load."""
import re
from datetime import datetime
from django.http import JsonResponse
from django.utils.crypto import salted_hmac
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET
from curriculum_api.session_media_policy import active_artifacts, prelecture_artifact
from curriculum_api.session_results_policy import instant
from login.permissions import require_access
from engagement_api.feedback import QUALITY_DASHBOARD_HIDDEN_FORM_TITLE_PATTERN
from engagement_api.feedback_analytics import question_analytics
from .hub_detail import assessment, current_analyses, session_detail
from . import hub_impact, hub_internal, hub_team
from .hub_calls import duration, lecture_calls, linked_calls
from .hub_teaching import VERSION as TEACHING_VERSION, lecture_detail, lecture_id, saved_lectures
from .models import HubAnalysis
from .hub_sources import MISSED, inventory, external, excluded_profiles, lms, UK, START


def number(value):
    try:
        n = float(value)
        return n if 1 <= n <= 5 else None
    except (TypeError, ValueError):
        return None


def sessions(*, include_calls=True, team=False):
    rows, unmatched = [], []
    if team:
        records = [r for r in inventory(since=hub_team.START_DAY) if hub_team.eligible(r)]
        jobs = current_analyses(session_ids=[r['id'] for r in records]) if records else {}
    else:
        jobs = current_analyses()
        records = list(inventory())
    linked = linked_calls(records) if include_calls else {}
    for r in records:
        b = r['lms']
        if r.get('unlinked'):
            unmatched.append(dict(id='booking-'+b['booking'], date=r['date'],kind=r['kind'],
                                  coach=b['owner_name'],learner=b['full_name'],programme=b['programme']))
            continue
        row = dict(id=r['id'], date=r['date'], kind=r['kind'], **assessment(r, jobs),
                   coach=b['owner_name'] if b else r['coach_name'], programme=b['programme'] if b else r['program_name'],
                   learner=b['full_name'] if b else r['learner_name'], matched=bool(b), transcript=bool(r['synced']),
                   detailAvailable=bool(b and r['uniqueMeeting']),
                   endedLms=r['ended'], nativeLms=r['native'],
                   active=bool(b and (b['lifecycle_status'] or '').lower()=='active'),
                   old=dict(rag=r['rag'],score=number(r['score']),version=r['prompt_version'] or 'Unversioned',
                            metrics=r['metrics'] or []) if not team and r['completed'] and r['block'] != MISSED else None)
        if r['id'] in linked:
            calls_for_session = linked[r['id']]
            row['callSummary'] = dict(count=len(calls_for_session),
                                      recorded=sum(bool(c['recordings']) for c in calls_for_session))
        rows.append(row)
    rows.sort(key=lambda row: row['date'], reverse=True)
    return dict(sessions=rows,unmatched=unmatched,start=hub_team.START_DAY if team else START)


def quality_records(rows):
    """Keep account matching local. Never include the lookup email in a Hub response."""
    if not rows:
        return []
    excluded = {r['email'] for r in excluded_profiles() if r['email']}
    return [row for row in rows if row.pop('lookup_email', None) not in excluded]


def history():
    return dict(history=quality_records(external('sessions',"""
      SELECT r.id::text,CASE WHEN r.payload->>'reviewType'='FORM_PROGRESS_REVIEW' THEN 'PR' ELSE 'MCM' END kind,
        (r.starts_at AT TIME ZONE 'Europe/London')::date date,r.status,
        r.payload #>> '{coach,name}' coach, lower(trim(r.payload #>> '{learner,email}')) lookup_email,
        (select jsonb_agg(jsonb_build_array(k,v->>'rating')) from jsonb_each(
          case when jsonb_typeof(r.payload #> '{form,criteria}')='object' then r.payload #> '{form,criteria}'
          else '{}'::jsonb end) x(k,v)) metrics
      FROM lms_quality.review r WHERE r.payload->>'reviewType' IN
      ('FORM_PROGRESS_REVIEW','FORM_MONTHLY_COACHING') ORDER BY starts_at DESC""")))


def feedback():
    records = question_analytics(None,dashboard=True,classifications_only=True)['insights']['classification']['responses']
    return dict(responses=[dict(id='feedback-'+str(r['responseId']), name=r['respondent'] or 'Anonymous',
        type=r['formType'].replace('_',' ').capitalize(), text=r['formTitle'],
        sentiment=r['classification'].capitalize(), score=r['score'],
        date=datetime.fromisoformat(r['submittedAt']).astimezone(UK).date() if r['submittedAt'] else '',
        tForm=bool(re.search(QUALITY_DASHBOARD_HIDDEN_FORM_TITLE_PATTERN,r['formTitle'],re.I))) for r in records])


def teaching():
    rows = lms("""
      SELECT o.id::text id,m.title,m.tutor_name tutor,m.tutor_email,m.programme_name programme,m.group_name "group",
        (coalesce(o.actual_start,o.scheduled_start) AT TIME ZONE 'Europe/London')::date date,
        o.participant_count learners,coalesce(a.status,'Not analysed') score,
        o.actual_start, o.actual_end
      FROM curriculum.live_session_occurrences o JOIN curriculum.live_sessions s ON s.id=o.live_session_id
      JOIN curriculum.modules m ON m.module_catalogue_id=s.module_catalogue_id
      LEFT JOIN LATERAL (SELECT status FROM quality_hub.quality_teachinganalysis
        WHERE occurrence_id=o.id::text ORDER BY requested_at DESC LIMIT 1) a ON true
      WHERE m.deleted_at IS NULL AND NOT coalesce(m.is_programme_deleted,false)
        AND lower(coalesce(o.status,'')) NOT IN ('cancelled','canceled')
      ORDER BY date DESC NULLS LAST""")
    completed = set(saved_lectures().values_list('session_id', flat=True))
    pending = dict(HubAnalysis.objects.filter(form_version=TEACHING_VERSION,
                   session_id__startswith='lecture:', status__in=['queued', 'running', 'failed'])
                   .order_by('updated_at').values_list('session_id', 'status'))
    recordings = lms("""
        SELECT occurrence_id, jsonb_build_object(
          'lmsRetainedDuplicate', metadata::jsonb->'lmsRetainedDuplicate',
          'lmsBunnyRecording', metadata::jsonb->'lmsBunnyRecording') AS metadata
        FROM curriculum.live_session_artifacts
        WHERE artifact_type='recording' AND occurrence_id=ANY(%s)
    """, [[r['id'] for r in rows]]) if rows else []
    recorded = {r['occurrence_id'] for r in active_artifacts(recordings) if not prelecture_artifact(r)}
    now = datetime.now(UK)
    for row in rows:
        key = lecture_id(row['id'])
        if key in completed:
            row.update(unified=True, score='Completed')
        elif key in pending:
            row['analysisStatus'] = pending[key]
        start, end = instant(row.pop('actual_start', None)), instant(row.pop('actual_end', None))
        row['heldSeconds'] = int((end - start).total_seconds()) if start and end and start < end <= now else None
        row['actualStart'] = start.isoformat() if row['heldSeconds'] is not None else None
        row['recordingLinked'] = row['id'] in recorded
        email = (row.pop('tutor_email') or '').strip().casefold()
        row['tutorKey'] = salted_hmac('quality-hub.teaching.tutor', email, algorithm='sha256').hexdigest() if email else None
    return dict(teaching=rows)


def actions():
    return dict(tickets=lms("""select id,title,status,assignee_label owner,due_date due,priority
         from quality_hub.quality_correctiveticket order by created_at desc"""),
        plans=lms("""select id,title,status,owner_label owner,due_date due from quality_hub.quality_actionplan
         order by created_at desc"""),
        findings=lms('select id,title,severity,status from quality_hub.quality_internalfinding'),
        signed=lms("""select source_type,source_id from quality_hub.quality_qualityreview
          where signed_at is not null and status='signed'"""))


def calls(*, internal=False):
    rows=external('calls',"""
    WITH line AS (SELECT num,dense_rank() OVER (ORDER BY first_id) AS n FROM
        (SELECT btrim(zoom_phone_number) num,min(id) first_id FROM public.callcenter_agent
         WHERE nullif(btrim(zoom_phone_number),'') IS NOT NULL GROUP BY 1) x),
    ck AS (SELECT zoom_account_id,call_id,count(*) AS n FROM public.dashboard_zoom_phone_call GROUP BY 1,2),
    rec AS (SELECT r.zoom_account_id,r.call_id,jsonb_agg(jsonb_build_object('transcript',r.transcript_status,'state',a.state,
        'rating',CASE WHEN a.state='ready' THEN a.result->>'call_rating' END,
        'score',CASE WHEN a.state='ready' AND a.result->>'call_rating' IS NULL
        THEN a.result->>'agent_quality_score' END) ORDER BY r.started_at,r.id) items
        FROM public.dashboard_zoom_phone_recording r
        LEFT JOIN LATERAL (SELECT state,result FROM public.callcenter_ai_analysis WHERE recording_id=r.id
                           ORDER BY created_at DESC,id DESC LIMIT 1) a ON true GROUP BY 1,2)
    SELECT c.id::text id, lower(trim(m.learner_email)) lookup_email,
        g.id::text agent,coalesce(nullif(btrim(concat_ws(' ',u.first_name,u.last_name)),''),
        g.display_name,'Unknown') employee, l.n line,(c.answered_at IS NOT NULL) answered,
        (c.started_at AT TIME ZONE 'Europe/London')::date date, c.duration_seconds seconds,
        to_char(c.started_at AT TIME ZONE 'Europe/London','HH24:MI') AS time,
        coalesce(rec.items,'[]'::jsonb) recordings
    FROM public.callcenter_call_match m JOIN public.dashboard_zoom_phone_call c ON c.id=m.call_id
    JOIN public.callcenter_agent g ON g.id=m.agent_id LEFT JOIN public.auth_user u ON u.id=g.user_id
    LEFT JOIN line l ON l.num=btrim(g.zoom_phone_number)
    LEFT JOIN ck ON ck.zoom_account_id=c.zoom_account_id AND ck.call_id=c.call_id
    LEFT JOIN rec ON ck.n=1 AND rec.zoom_account_id=c.zoom_account_id AND rec.call_id=c.call_id
    ORDER BY c.started_at DESC NULLS LAST,c.id DESC""")
    if len({r['id'] for r in rows})!=len(rows):
        raise ValueError('Duplicate call')
    rows = quality_records(rows)
    for r in rows:
        r['line']=f"Line {r['line']:02}" if r['line'] else 'No line'
        r['duration']=duration(r.pop('seconds'))
        r['transcript']=any(a['transcript']=='ready' for a in r['recordings'])
        for a in r['recordings']:
            if not internal:
                a.pop('state', None)
            a['score']=number(a['score'])
            a['rating']={'excellent':'Excellent','good':'Good','bad':'Bad','not_rated':'Not rated'}.get(a['rating'])
        r['rating']=', '.join(a['rating'] for a in r['recordings'] if a['rating']) or '—'
    return dict(calls=rows)


READERS = {'sessions':sessions, 'history':history, 'feedback':feedback, 'teaching':teaching,
           'actions':actions, 'calls':calls, 'lecture-calls':lecture_calls}


@never_cache
@require_GET
@require_access('super-admin')
def hub(request, source):
    if source not in READERS and source not in ('session', 'lecture', 'session-recording', 'session-moments'):
        return JsonResponse({'error':'Unknown source'},status=404)
    try:
        if request.GET.get('focus') == 'internal':
            if source not in hub_internal.SOURCES:
                return JsonResponse({'error': 'Unknown source'}, status=404)
            if source == 'sessions':
                data = sessions(include_calls=False)
            elif source == 'calls':
                data = calls(internal=True)
            else:
                data = READERS[source]()
            return JsonResponse(hub_internal.summarise(source, data))
        if request.GET.get('focus') == 'highlights':
            if source not in hub_impact.SOURCES:
                return JsonResponse({'error': 'Unknown source'}, status=404)
            data = sessions(include_calls=False) if source == 'sessions' else READERS[source]()
            return JsonResponse(hub_impact.highlights(source, data))
        if source == 'lecture' or (source == 'lecture-calls' and 'id' in request.GET):
            key = request.GET.get('id', '')
            if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', key):
                return JsonResponse({'error': 'Invalid lecture'}, status=400)
            if source == 'lecture-calls':
                return JsonResponse(lecture_calls(key))
            report = lecture_detail(key, include_evidence=request.GET.get('evidence') == '1')
            if not report:
                return JsonResponse({'error': 'Lecture unavailable'}, status=404)
            return JsonResponse(report)
        if source == 'sessions' and request.GET.get('scope') == 'team':
            return JsonResponse(sessions(team=True))
        if source in ('session', 'session-recording', 'session-moments'):
            key = request.GET.get('id', '')
            if not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}|lms-[1-9][0-9]{0,18}', key):
                return JsonResponse({'error':'Invalid session'},status=400)
            if source == 'session-moments':
                from .video.reports import team_moments
                return JsonResponse(team_moments(key))
            if source == 'session-recording':
                from .hub_recording import recording
                return recording(request.login_account, key)
            result = (session_detail(key, team=True) if request.GET.get('scope') == 'team'
                      else session_detail(key))
            if not result:
                return JsonResponse({'error':'No verified session'},status=404)
            return JsonResponse(result)
        return JsonResponse(READERS[source]())
    except Exception:
        # Never send database diagnostics, source content or connection details to the browser.
        return JsonResponse({'error':'Quality source unavailable','source':source},status=503)
