"""Edit the feedback on reviewed work without touching the decision itself."""
import json
import logging

from django.db import DatabaseError, connections, transaction
from django.http import JsonResponse
from django.utils import timezone

from coach_api.auth import is_coach_view_as
from coach_api.marking.infrastructure.queue_sql import (
    MARKING_QUEUE_CANONICAL_OWNER_SQL, MARKING_QUEUE_EXCLUDE_DRAFTS_SQL, MARKING_AUDIT_SQL,
)
from coach_api.feedback_format import feedback_plain_text, sanitize_feedback
from learner_api.assignment_attempts import document
from learner_api.feedback_amendments import (
    FEEDBACK_AMENDMENTS_KEY, amendments, can_edit_feedback, feedback_revision, feedback_state,
    replaced_feedback_sql,
)
from learner_api.submission_audit import SUBMISSION_AUDIT_SQL, record_submission_row

logger = logging.getLogger(__name__)

EDIT_ACTION = 'edit_feedback'
STALE = 'This feedback changed since you opened it. Reload the page before editing.'
NOT_REVIEWED = 'Feedback can be edited only after the work has been reviewed.'
UNCHANGED = 'The feedback has not changed.'
MARKING_FEEDBACK_MAX_LENGTH = 20000
NOT_DRAFT = MARKING_QUEUE_EXCLUDE_DRAFTS_SQL


def clean_feedback(payload):
    """The sanitised text, or ValueError with a message the coach can act on."""
    value = payload.get('feedback')
    if not isinstance(value, str) or len(value) > MARKING_FEEDBACK_MAX_LENGTH:
        raise ValueError(f'Feedback must be text of up to {MARKING_FEEDBACK_MAX_LENGTH:,} characters.')
    feedback = sanitize_feedback(value.strip())
    if not feedback_plain_text(feedback):
        raise ValueError('Write feedback for the learner before saving.')
    return feedback


def editor_name(request):
    """The person really signed in; never a name supplied by the client."""
    coach = getattr(request, 'coach_staff', None)
    name = str(getattr(coach, 'username', '') or getattr(coach, 'email', '')
               or getattr(request, 'coach_email', '') or 'Progress Coach').strip()
    if is_coach_view_as(request):
        admin = getattr(request, 'coach_view_as_admin', None)
        admin_name = str(getattr(admin, 'username', '') or getattr(admin, 'email', '')
                         or 'Administrator').strip()
        name = f'{admin_name} (for {name})'
    return name[:255]


def save_feedback_edit(request, submission_id, allowed_learner_ids, payload):
    try:
        feedback = clean_feedback(payload)
    except ValueError as exc:
        return JsonResponse({'detail': str(exc)}, status=400)
    if not allowed_learner_ids:
        return JsonResponse({'detail': 'Submission not found.'}, status=404)
    scope = f'id=%s AND learner_id=ANY(%s) AND {MARKING_QUEUE_CANONICAL_OWNER_SQL} AND {NOT_DRAFT}'
    try:
        with transaction.atomic(using='enrolment'), connections['enrolment'].cursor() as cursor:
            cursor.execute(f'''SELECT status,coach_feedback,reviewed_by,reviewed_at,full_submission
                FROM "Learner".learning_reflection_submissions WHERE {scope} FOR UPDATE''',
                [str(submission_id), allowed_learner_ids])
            row = cursor.fetchone()
            if not row:
                return JsonResponse({'detail': 'Submission not found.'}, status=404)
            status, previous, reviewed_by, reviewed_at, stored = row
            content = document(stored)
            if not can_edit_feedback(status, reviewed_at, content):
                return JsonResponse({'detail': NOT_REVIEWED}, status=409)
            history = amendments(content)
            if payload.get('revision') != feedback_revision(previous, reviewed_at, len(history)):
                return JsonResponse({'detail': STALE}, status=409)
            if feedback == (previous or ''):
                return JsonResponse({'detail': UNCHANGED}, status=400)
            history = [*history, {
                'editedAt': timezone.now().isoformat(), 'editedBy': editor_name(request),
                'reason': 'feedback_edited', 'previousFeedback': previous or '',
                'reviewedBy': reviewed_by or '', 'reviewedAt': reviewed_at.isoformat(), 'status': status,
            }]
            # Only the text and its history: status, reviewer and review date
            # still describe the original decision.
            cursor.execute(f'''UPDATE "Learner".learning_reflection_submissions
                SET coach_feedback=%s,
                    full_submission=jsonb_set(coalesce(full_submission,'{{}}'::jsonb), %s::text[], %s::jsonb, true)
                WHERE {scope} RETURNING {MARKING_AUDIT_SQL}''',
                [feedback, [FEEDBACK_AMENDMENTS_KEY], json.dumps(history),
                 str(submission_id), allowed_learner_ids])
            audited = cursor.fetchone()
    except DatabaseError:
        logger.exception('Could not save a Coach feedback edit.')
        return JsonResponse({'detail': 'The feedback could not be saved. Please try again.'}, status=502)
    record_submission_row(audited)
    return JsonResponse({
        'id': str(submission_id), 'status': status, 'coachFeedback': feedback,
        **feedback_state({**content, FEEDBACK_AMENDMENTS_KEY: history}, status, feedback, reviewed_at),
    })


def archive_replaced_feedback(cursor, request, submission_id, allowed_learner_ids, feedback, blocked_sql):
    """Keep the old text when a changed decision is about to overwrite it.

    Its own statement, so the decision itself never writes the learner's document;
    the caller runs both in one transaction.
    """
    archived, params = replaced_feedback_sql(feedback, editor_name(request))
    cursor.execute(f'''UPDATE "Learner".learning_reflection_submissions SET full_submission={archived}
        WHERE id=%s AND learner_id=ANY(%s) AND {MARKING_QUEUE_CANONICAL_OWNER_SQL} AND NOT ({blocked_sql}) AND {NOT_DRAFT}''',
        [*params, str(submission_id), allowed_learner_ids])
