"""Read only the booked learner's review and recorded attendance. No live sync."""
import json
import re

from .hub_assessment import VERSIONS, SATISFACTION_SLOT
from .hub_sources import MISSED, UK, inventory, lms
from .hub_calls import linked_calls
from .models import HubAnalysis


REVIEW = """
SELECT coalesce(nullif(trim(l.email),''),e.learner_email) AS email,
 coalesce(nullif(trim(co.cohort_name),''),l.cohort) AS cohort,
 e.status, e.target_date, e.scheduled_date, e.review_completed_at,
 i.id AS native_id, ci.id AS imported_id,
 coalesce(i.completed_at,ci.completed_at) AS completed_at,
 coalesce(i.definition_snapshot,ci.template_snapshot) AS snapshot,
 CASE WHEN i.id IS NOT NULL THEN (
    SELECT jsonb_object_agg(a.field_id::text,a.answer)
    FROM curriculum.review_instance_answers a WHERE a.review_instance_id=i.id
 ) ELSE ci.answers END AS answers
FROM "Learner".coach_calendar_event e
JOIN "Learner".learners l ON l.id=e.learner_id
LEFT JOIN curriculum.cohorts co ON co.cohort_id=l.cohort_id AND co.programme_id=l.programme_id
LEFT JOIN curriculum.review_instances i ON i.id=e.review_instance_id AND i.calendar_event_id=e.id
 AND i.learner_id=e.learner_id AND i.programme_id=l.programme_id
 AND i.review_template_id=e.review_template_id AND i.status='completed' AND NOT starts_with(e.event_key,'imported-review:')
LEFT JOIN "Coach".coach_imported_review_instance ci ON ci.event_key=e.event_key
 AND ci.learner_id=e.learner_id AND ci.status='completed'
 AND lower(trim(ci.owner_email))=lower(trim(e.owner_email))
 AND EXISTS (SELECT 1 FROM "Learner".reviews rr WHERE rr.id=ci.source_review_id
             AND rr.learner_id=e.learner_id AND e.event_key='imported-review:'||rr.aptem_review_id)
WHERE e.id::text=%s AND e.learner_id::text=%s AND e.graph_event_id=%s
AND lower(trim(e.owner_email))=%s AND e.event_type=%s AND e.scheduled_date=%s
AND lower(coalesce(e.status,'')) NOT IN ('cancelled','canceled')
"""

ATTENDANCE = """
SELECT a.role,a.expected,a.attended,a.status,a.total_attendance_seconds AS seconds,
 a.display_name, a.email, a.report_ids,
 coalesce(nullif(a.actual_display_name,''),a.display_name) AS name,a.actual_record_ids
FROM "Learner".coach_calendar_event e
JOIN "Coach".coach_meeting_attendance a ON a.calendar_event_id=e.id
 AND a.event_key=e.event_key AND a.graph_event_id=e.graph_event_id
 AND a.learner_id=e.learner_id AND lower(trim(a.owner_email))=lower(trim(e.owner_email))
WHERE e.id::text=%s AND e.learner_id::text=%s AND e.graph_event_id=%s
AND lower(trim(e.owner_email))=%s AND e.event_type=%s AND e.scheduled_date=%s
AND a.is_current ORDER BY a.expected DESC,a.role,a.id
"""

REVIEWER = """
SELECT nullif(trim(concat_ws(' ',u.first_name,u.last_name)),'') AS reviewer, w.owner_id
FROM quality_hub.quality_iqareviewwork w
LEFT JOIN quality_hub.quality_user u ON u.id=w.owner_id
WHERE w.session_id::text=%s
"""

SUPPORT = ('i feel well supported by my tutor/coach and know where to go '
           'if i need help or additional support.')


def unpack(value):
    return json.loads(value) if isinstance(value, str) else value


def feedback(review):
    """Resolve options against the saved form, never by position or a current template."""
    snapshot = unpack(review['snapshot'])
    answers = unpack(review['answers'])
    native = review['native_id'] is not None
    if not isinstance(snapshot, dict) or not isinstance(answers, dict):
        return []
    if not native and (snapshot.get('templateSource') or {}).get('family') != 'MCM':
        return []
    results = []
    seen = set()
    for section in snapshot.get('sections') or []:
        if section.get('enabled') is False or not re.fullmatch(
                r'Learner Feedback on Teaching & Curriculum(?: \(\d+ minutes\))?', section.get('title') or '', re.I):
            continue
        for field in section.get('fields') or []:
            if field.get('enabled') is False or field.get('parentFieldId') or field.get('conditionValue'):
                continue
            if native:
                if field.get('fieldType') != 'list_item':
                    continue
                key = field.get('id')
                options = (field.get('configuration') or {}).get('options')
            else:
                if field.get('aptemType') != 5:
                    continue
                key, options = field.get('key'), field.get('options')
            question = (field.get('title') or '').strip()
            value = answers.get(str(key))
            if not key or not question or not isinstance(options, list) or not isinstance(value, str):
                continue
            if not value.strip() or value.strip() not in [o.strip() for o in options if isinstance(o, str)]:
                continue
            if key in seen:
                return []
            seen.add(key)
            title = re.sub(r'^\d+[.)]\s*', '', ' '.join(question.casefold().split()))
            results.append(dict(question=question, answer=value.strip(), support=title == SUPPORT, key=key))
    return results


def params(row):
    b = row['lms']
    return [b['booking'], b['learner_key'], b['graph_event_id'], b['owner'], b['event_type'], b['scheduled_date']]


def review_for(row):
    records = lms(REVIEW, params(row))
    if len(records) != 1:
        raise ValueError('Booking changed or duplicate review')
    review = records[0]
    items = feedback(review) if row['kind'] == 'MCM' and review['status'] == 'completed' else []
    support = [item for item in items if item['support']]
    return review, items, support[0] if len(support) == 1 else None


def satisfaction_cue(row):
    review, _, item = review_for(row)
    if not item:
        return None
    origin = ('curriculum', review['native_id']) if review['native_id'] is not None else ('imported', review['imported_id'])
    return dict(id='F1', sessionId=row['id'], text=f"{item['question']} Answer: {item['answer']}",
                sourceReference=f"lms-review:{origin[0]}:{origin[1]}:{item['key']}")


def participant(record, meeting_roles):
    # Presenter is a Teams privilege, never evidence of the person's session role.
    roles = {'coach': 'Coach', 'learner': 'Learner', 'employer': 'Manager'}
    ids = unpack(record['actual_record_ids']) or []
    actual = {meeting_roles[key] for key in ids if meeting_roles.get(key)}
    return dict(name=record['name'], sessionRole=roles.get(record['role']) if record['expected'] else None,
                meetingRole=next(iter(actual)) if len(actual) == 1 else None,
                attended=record['attended'], seconds=record['seconds'], status=record['status'])


def current_analyses(session_id=None, *, session_ids=None):
    jobs = HubAnalysis.objects.order_by('-created_at')
    if session_id is not None:
        jobs = jobs.filter(session_id=session_id)
    if session_ids is not None:
        jobs = jobs.filter(session_id__in=session_ids)
    latest = {}
    for job in jobs:
        if job.pilot_slot == SATISFACTION_SLOT and job.status != 'completed':
            continue  # A pending or failed revision cannot replace the original.
        latest.setdefault(job.session_id, job)
    return latest


def assessment(row, jobs):
    job = jobs.get(row['id'])
    version = VERSIONS[row['kind']][0]
    state = row['block'] or 'Awaiting checks'
    if state == MISSED:
        return dict(state=MISSED, version=version, answers=[])
    if job:
        state = ('Outdated' if job.source_version != row['sourceVersion'] or row['block']
                 or job.form_version != version else job.status.capitalize())
    if job and state == 'Completed' and job.result['answers']:
        return dict(state=state, version=version, answers=job.result['answers'],
                    programmeVersion=job.result['programme']['version'], ksbs=job.result['ksbFindings'])
    return dict(state=state, version=version, answers=[])


def session_detail(session_id, *, team=False):
    row = next(inventory(session_id), None)
    if not row or not row['lms'] or not row['uniqueMeeting']:
        return None
    if team:
        from .hub_team import eligible
        if not eligible(row):
            return None
    review, items, support = review_for(row)
    records = lms(ATTENDANCE, params(row))
    if row.get('report_key'):
        records = [a for a in records if row['graph_report_id'] in (unpack(a['report_ids']) or [])]
    attendees = [participant(a, row.get('meeting_roles') or {}) for a in records]
    managers = [a for a in records if a['expected'] and a['role'] == 'employer']
    manager = managers[0] if len(managers) == 1 and not (row.get('manager_name') or row.get('manager_email')) else {}
    work = lms(REVIEWER, [session_id])
    reviewer = work[0]['reviewer'] if len(work) == 1 else None
    completed = review['review_completed_at'] or review['completed_at']
    details = dict(sessionId=session_id, assessment=assessment(row, current_analyses(session_id)),
                learnerEmail=review['email'], cohort=review['cohort'] or row.get('group_name'),
                manager=row.get('manager_name') or manager.get('display_name'),
                managerEmail=row.get('manager_email') or manager.get('email'), subject=row.get('subject'),
                status=review['status'], planned=review['target_date'] or review['scheduled_date'],
                completed=completed.astimezone(UK).date() if completed else None,
                actualStart=row['begins'] if row['ended'] else row['actual_start_at'],
                actualEnd=row['ends'] if row['ended'] else row['actual_end_at'],
                reviewer=reviewer, assigned=any(w['owner_id'] for w in work), attendance=attendees,
                feedback=[dict(question=x['question'], answer=x['answer']) for x in items],
                satisfaction=[dict(question=support['question'], answer=support['answer'])] if support else [])
    linked = linked_calls([row])
    if session_id in linked:
        details['calls'] = linked[session_id]
    return details
