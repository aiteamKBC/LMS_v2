"""Course-coach ownership and review rules for isolated personal submissions."""
import copy
from datetime import datetime

from django.db import connections
from django.utils import timezone

from curriculum_api.archive_state import live_sql
from . import personal_learning_store as store
from .feedback_amendments import REVIEWED_STATUSES
from coach_api.feedback_format import feedback_plain_text, sanitize_feedback


def normal(value):
    return str(value or '').strip().casefold()


def coach_candidates():
    from coach_api.identities import coach_identities
    return [{'id': row.id, 'uuid': str(row.uuid), 'name': row.username or '', 'email': row.email or ''}
            for row in coach_identities()
            if normal(row.status) not in {'archived', 'inactive', 'disabled'}]


def resolve_coach(assignment, candidates):
    """Resolve one normalized curriculum coach to exactly one active staff row."""
    email = normal(assignment.get('coach_email'))
    name = normal(assignment.get('coach_name'))
    if not email and name in {'', 'unassigned', 'emptystring'}:
        return None
    matches = [row for row in candidates if (normal(row['email']) == email if email else
               name in {normal(row['name']), normal(row['email']), str(row['id']), normal(row['uuid'])})]
    return matches[0] if len(matches) == 1 else None


def resolve_coaches(assignments, candidates):
    """Resolve all assignments without granting access through a first-row rule."""
    resolved = []
    seen = set()
    for assignment in assignments:
        coach = resolve_coach(assignment, candidates)
        if coach and coach['id'] not in seen:
            seen.add(coach['id'])
            resolved.append(coach)
    return resolved


def _coach_assignments(cur, group_ids):
    if not group_ids:
        return {}
    cur.execute(f'''SELECT link.group_id,coach.name AS coach_name,coach.email AS coach_email
        FROM curriculum.group_coaches link
        JOIN curriculum.coaches coach ON coach.id=link.coach_id AND {live_sql('coach')}
        WHERE link.group_id=ANY(%s)
        ORDER BY link.group_id,lower(coach.name),lower(coach.email),coach.id''',
        [sorted(set(group_ids))])
    assignments = {}
    for group_id, name, email in cur.fetchall():
        assignments.setdefault(str(group_id), []).append({
            'coach_name': name or '', 'coach_email': email or '',
        })
    return assignments


def module_coach(module_id):
    with connections['enrolment'].cursor() as cur:
        cur.execute(f'''SELECT m.group_id FROM curriculum.modules m
            JOIN curriculum.groups g ON g.group_id=m.group_id AND {live_sql('g')}
            WHERE m.module_catalogue_id=%s AND {live_sql('m')}''', [module_id])
        row = cur.fetchone()
        assignments = _coach_assignments(cur, [row[0]]) if row and row[0] else {}
    coaches = resolve_coaches(assignments.get(str(row[0]), []) if row else [], coach_candidates())
    if not coaches:
        return None
    if len(coaches) == 1:
        return coaches[0]
    return {
        'id': None, 'uuid': '',
        'name': ', '.join(coach['name'] for coach in coaches),
        'email': '', 'assigned': coaches,
    }


def review_courses(request, submission_id=None):
    params = []
    clause = ''
    if submission_id:
        clause = " AND EXISTS (SELECT 1 FROM jsonb_each(e.submissions) s WHERE s.value->>'id'=%s)"
        params.append(str(submission_id))
    with connections['enrolment'].cursor() as cur:
        cur.execute(f'''SELECT e.account_id,e.module_id,e.submissions,a."Display_name",a."Email",m.group_id
            FROM "Learner".personal_course_enrolments e
            JOIN login."Login_accounts" a ON a.id=e.account_id
            JOIN curriculum.modules m ON m.module_catalogue_id=e.module_id AND {live_sql('m')}
            JOIN curriculum.groups g ON g.group_id=m.group_id AND {live_sql('g')}
            WHERE e.submissions<>'{{}}'::jsonb''' + clause, params)
        rows = cur.fetchall()
        assignments = _coach_assignments(cur, [row[5] for row in rows if row[5]])
    candidates = coach_candidates()
    for owner, module_id, submissions, name, email, group_id in rows:
        coaches = resolve_coaches(assignments.get(str(group_id), []), candidates)
        coach = next((item for item in coaches if item['id'] == request.coach_staff.id), None)
        if not coach:
            continue
        # Covers both an administrator viewing their own coach and accounts
        # linked to the same person under another login.
        if owner == request.login_account.id or normal(email) in {normal(request.login_account.email), normal(coach['email'])}:
            continue
        yield {'accountId': owner, 'moduleId': module_id, 'learner': name or email,
               'submissions': store.json_value(submissions, dict), 'coach': coach}


def submission_item(course, submission):
    submitted = datetime.fromisoformat(submission['submittedAt']) if submission.get('submittedAt') else None
    elapsed = max((timezone.now() - submitted).days, 0) if submitted else 0
    status = 'pending' if submission.get('status') == 'submitted_for_tutor_review' else submission.get('status', 'draft')
    name = course['learner']
    monthly = submission.get('monthlyAssignment') or {}
    sections = [{'label': label, 'text': str(source.get(key) or '')} for source, key, label in [
        (submission, 'assignmentAnswer', 'Assignment answer'), (submission, 'whatYouLearned', 'What I learned'),
        (submission, 'businessImpact', 'Business impact'), (monthly, 'understood', 'Understanding'),
        (monthly, 'gainedSkills', 'Skills gained'), (monthly, 'lmsReflection', 'Monthly reflection'),
        (monthly, 'integratedReflection', 'Integrated understanding'), (monthly, 'careerImpact', 'Career impact'),
        (monthly, 'jobImpact', 'Job impact'), (monthly, 'employerImpact', 'Employer impact'),
        (monthly, 'actionPlan', 'Action plan'), (monthly, 'epaPreparedness', 'EPA preparedness')]
        if source.get(key)]
    for claim in monthly.get('claims') or []:
        sections.append({'label': f"KSB {claim.get('code', '')}", 'text': str(claim.get('explanation') or '')})
    for slide in monthly.get('slides') or []:
        sections.append({'label': f"Slide: {slide.get('title', '')}", 'text': str(slide.get('body') or '')})
    for file in monthly.get('evidence') or []:
        if file.get('url'):
            sections.append({'label': 'Evidence link', 'text': str(file['url'])})
    return {**submission, 'id': submission['id'], 'learnerKind': 'commercial', 'contentSections': sections,
            'learnerId': f"pl.{course['accountId']}.study.{course['moduleId']}", 'learner': name,
            'initials': ''.join(part[0].upper() for part in name.split()[:2]),
            'programme': submission.get('programmeName', ''), 'module': submission.get('moduleTitle', ''),
            'week': submission.get('weekTitle', ''), 'plannedOtjh': '', 'status': status,
            'learningReflection': submission.get('learningReflection') or submission.get('feedback') or '',
            'ksbCodes': submission.get('ksbCodes') or [], 'ksbExplanations': submission.get('ksbExplanations') or {},
            'confidenceBefore': submission.get('confidenceBefore') or {}, 'confidenceAfter': submission.get('confidenceAfter') or {},
            'selectedBenefits': submission.get('selectedBenefits') or [], 'evidenceFiles': submission.get('evidenceFiles') or [],
            'qualityScore': submission.get('qualityScore', 0), 'version': submission.get('version', 1),
            'submittedDisplay': submitted.strftime('%d/%m/%Y %H:%M') if submitted else '--',
            'elapsedDays': elapsed, 'isOverdue': status == 'pending' and elapsed >= 7, 'personalLearning': True,
            'canEditFeedback': bool(submission.get('reviewedAt')) and submission.get('status') in REVIEWED_STATUSES,
            'feedbackRevision': str(submission.get('version', 1)),
            'feedbackHistory': [{'editedAt': row.get('reviewedAt') or '', 'editedBy': row.get('reviewedBy') or '',
                                 'reason': 'feedback_edited', 'previousFeedback': row.get('previousFeedback') or ''}
                                for row in reversed(submission.get('reviewHistory') or [])
                                if row.get('event') == 'feedback_edited']}


def edit_feedback(state, submission_id, payload, actor, coach):
    """Replace the feedback text only; the decision and its date stay as recorded."""
    from coach_api.feedback_edit import NOT_REVIEWED, STALE, UNCHANGED, clean_feedback
    submission = next((s for s in state['submissions'].values() if s.get('id') == str(submission_id)), None)
    if not submission or submission.get('status') == 'draft':
        raise LookupError('Submitted work not found.')
    if not submission.get('reviewedAt') or submission.get('status') not in REVIEWED_STATUSES:
        raise ValueError(NOT_REVIEWED)
    if payload.get('revision') != str(submission.get('version', 1)):
        raise ValueError(STALE)
    feedback = clean_feedback(payload)
    previous = submission.get('coachFeedback') or ''
    if feedback == previous:
        raise ValueError(UNCHANGED)
    submission.setdefault('reviewHistory', []).append({
        'event': 'feedback_edited', 'decision': submission['status'], 'feedback': feedback,
        'previousFeedback': previous, 'reviewedAt': timezone.now().isoformat(),
        'reviewerAccountId': actor.id, 'reviewedBy': actor.display_name or actor.email,
        'courseCoachId': coach['id']})
    submission.update(coachFeedback=feedback, version=submission.get('version', 1) + 1)
    for record in [row for row in state['progress'] if row.get('submissionId') == str(submission_id)][-1:]:
        record['coachFeedback'] = feedback
    return {'id': str(submission_id), 'status': submission['status'], 'coachFeedback': feedback,
            'version': submission['version']}


def decide(state, submission_id, payload, actor, coach):
    submission = next((s for s in state['submissions'].values() if s.get('id') == str(submission_id)), None)
    if not submission or submission.get('status') == 'draft':
        raise LookupError('Submitted work not found.')
    if payload.get('version') != submission.get('version', 1):
        raise ValueError('This submission changed. Reload it before saving your review.')
    decision = payload.get('decision')
    feedback = sanitize_feedback(str(payload.get('feedback') or '').strip())
    if decision not in {'accepted', 'referred', 'rejected'}:
        raise ValueError('Choose accept or return the work for improvement.')
    if len(feedback) > 20000 or (decision != 'accepted' and not feedback_plain_text(feedback)):
        raise ValueError('Provide feedback of up to 20,000 characters for this decision.')
    records = [row for row in state['progress'] if row.get('submissionId') == str(submission_id)]
    if not records:
        raise ValueError('The learner has not finished submitting this activity. Ask them to complete the activity first.')
    record = records[-1]
    at = timezone.now().isoformat()
    name = actor.display_name or actor.email
    history = submission.setdefault('reviewHistory', [])
    history.append({'decision': decision, 'feedback': feedback, 'reviewedAt': at,
                    'reviewerAccountId': actor.id, 'reviewedBy': name, 'courseCoachId': coach['id'],
                    'submission': copy.deepcopy({key: value for key, value in submission.items() if key != 'reviewHistory'}),
                    'timeTrackingSessionId': record.get('timeTrackingSessionId')})
    submission.update(status=decision, coachFeedback=feedback, reviewedBy=name, reviewedAt=at,
                      locked=decision == 'accepted', version=submission.get('version', 1) + 1)
    record.update(passed=decision == 'accepted', reviewedAt=at, reviewedBy=name, coachFeedback=feedback)
    return {'id': str(submission_id), 'status': decision, 'reviewedAt': at, 'version': submission['version']}
