"""Amend the current, unreviewed assignment without resubmitting it."""
from copy import deepcopy
from datetime import datetime, timedelta
import json
import logging
import uuid

from django.db import DatabaseError, connections, transaction
from django.http import JsonResponse
from django.utils import timezone

from login.permissions import learner_self_or_admin
from .assignment_attempts import document, submission_attempts, timestamp
from .assignment_hours import lock_assignment_hours
from .monthly_assignment import words
from .submission_audit import SUBMISSION_AUDIT_SQL, record_submission_row

logger = logging.getLogger(__name__)
AMENDMENTS_KEY = 'assignmentAmendments'


def assignment_edit_state(content, status, submitted_at, reviewed_at=None, *, now=None):
    content = document(content)
    history = content.get(AMENDMENTS_KEY, [])
    valid_history = isinstance(history, list)
    if isinstance(submitted_at, str):
        try:
            submitted_at = datetime.fromisoformat(submitted_at.replace('Z', '+00:00'))
        except ValueError:
            submitted_at = None
    # A missing/ambiguous timestamp never opens an editing window.
    if not isinstance(submitted_at, datetime) or submitted_at.tzinfo is None:
        submitted_at = None
    expires_at = submitted_at + timedelta(hours=24) if submitted_at else None
    now = now or timezone.now()
    return {
        'canEdit': bool(status == 'submitted_for_tutor_review' and not reviewed_at
                        and content.get('submissionOrigin', 'learner') == 'learner'
                        and valid_history and submitted_at and submitted_at <= now < expires_at),
        'expiresAt': timestamp(expires_at),
        'revision': len(history) if valid_history else 0,
    }


@learner_self_or_admin(body_field='learnerId')
def amend_assignment(request):
    if request.method != 'PATCH':
        return JsonResponse({'error': 'Method not allowed.'}, status=405)
    try:
        payload = json.loads(request.body or b'{}')
    except (TypeError, ValueError):
        return JsonResponse({'error': 'Request body must be valid JSON.'}, status=400)
    allowed = {'learnerKind', 'learnerId', 'activityId', 'submissionId', 'revision', 'assignmentAnswer', 'addedFileIds'}
    if not isinstance(payload, dict) or set(payload) - allowed:
        return JsonResponse({'error': 'Only the assignment answer and additional files can be edited. Existing files cannot be removed or replaced.'}, status=400)
    kind = payload.get('learnerKind')
    learner_id = str(payload.get('learnerId') or '')
    activity_id = payload.get('activityId')
    answer = payload.get('assignmentAnswer')
    file_ids = payload.get('addedFileIds', [])
    revision = payload.get('revision')
    try:
        submission_id = str(uuid.UUID(str(payload.get('submissionId', ''))))
        if not isinstance(file_ids, list) or len(file_ids) > 20 or any(not isinstance(value, str) for value in file_ids):
            raise ValueError()
        file_ids = list(dict.fromkeys(str(uuid.UUID(value)) for value in file_ids))
    except (ValueError, TypeError, AttributeError):
        return JsonResponse({'error': 'A valid submission and up to 20 additional file IDs are required.'}, status=400)
    if (kind not in {'commercial', 'apprenticeship'} or not learner_id
            or not isinstance(activity_id, str) or not activity_id
            or not isinstance(answer, str) or type(revision) is not int or revision < 0):
        return JsonResponse({'error': 'The assignment identity, answer and saved revision are required.'}, status=400)
    try:
        with transaction.atomic(using='enrolment'):
            with connections['enrolment'].cursor() as cur:
                lock_assignment_hours(cur, kind, learner_id)
                cur.execute('''SELECT status, full_submission, submitted_at, reviewed_at, coach_feedback, reviewed_by
                    FROM "Learner".learning_reflection_submissions
                    WHERE id=%s AND learner_kind=%s AND learner_id=%s
                      AND activity_type='assignment' AND activity_id=%s FOR UPDATE''',
                    [submission_id, kind, learner_id, activity_id])
                row = cur.fetchone()
                if not row:
                    return JsonResponse({'error': 'Submission not found.'}, status=404)
                status, stored, submitted_at, reviewed_at, feedback, reviewer = row
                stored = document(stored)
                edit = assignment_edit_state(stored, status, submitted_at, reviewed_at)
                if not edit['canEdit']:
                    return JsonResponse({'error': 'Editing is closed. Assignments can be edited only within 24 hours of submission and before coach review.', 'assignmentEdit': edit}, status=409)
                if revision != edit['revision']:
                    return JsonResponse({'error': 'This submission was updated elsewhere. Close and reopen the editor before saving.'}, status=409)
                monthly = document(stored.get('monthlyAssignment'))
                if answer != stored.get('assignmentAnswer', '') and words(answer) < 120 and not document(monthly.get('answerFile')).get('id'):
                    return JsonResponse({'error': 'Your assignment answer needs at least 120 words or the existing approved answer file.'}, status=400)
                files = []
                if file_ids:
                    cur.execute('''SELECT id::text, original_filename FROM "Learner".evidence_files
                        WHERE learner_kind=%s AND learner_id=%s AND section_ref=%s
                          AND id::text=ANY(%s) AND status='approved' FOR SHARE''',
                        [kind, learner_id, activity_id, file_ids])
                    found = dict(cur.fetchall())
                    if set(found) != set(file_ids):
                        return JsonResponse({'error': 'Additional files must be successfully uploaded to this learner and assignment.'}, status=400)
                    files = [{'id': identity, 'name': found[identity], 'points': ''} for identity in file_ids]
                updated = deepcopy(stored)
                updated['assignmentAnswer'] = answer
                saved_evidence = monthly.get('evidence', [])
                if not isinstance(saved_evidence, list):
                    return JsonResponse({'error': 'The saved evidence could not be verified. Please contact support.'}, status=409)
                existing_ids = {str(item.get('id')) for item in saved_evidence if isinstance(item, dict)}
                existing_ids.update(str(document(monthly.get(key)).get('id')) for key in ('answerFile', 'uploadedPresentation'))
                added = [file for file in files if file['id'] not in existing_ids]
                if added:
                    updated['monthlyAssignment'] = {**deepcopy(monthly), 'evidence': deepcopy(saved_evidence) + added}
                names = stored.get('evidenceFiles') or []
                if not isinstance(names, list):
                    return JsonResponse({'error': 'The saved file list could not be verified. Please contact support.'}, status=409)
                names = list(names)
                names.extend(file['name'] for file in added if file['name'] not in names)
                updated['evidenceFiles'] = names
                changed = answer != stored.get('assignmentAnswer', '') or bool(added)
                if changed:
                    # Keep the original answer for each edit without creating another submission attempt.
                    updated[AMENDMENTS_KEY] = [*stored.get(AMENDMENTS_KEY, []), {
                        'amendedAt': timezone.now().isoformat(), 'previousAnswer': stored.get('assignmentAnswer', ''),
                        'addedFileIds': [file['id'] for file in added],
                    }]
                    # A coach may finish review while the learner has the editor open.
                    # The row lock serializes that verdict; the final predicate also
                    # checks the wall clock after waiting for any evidence locks.
                    cur.execute('''UPDATE "Learner".learning_reflection_submissions
                        SET full_submission=%s::jsonb, evidence_files=%s::jsonb
                        WHERE id=%s AND learner_kind=%s AND learner_id=%s AND activity_type='assignment'
                          AND activity_id=%s AND status='submitted_for_tutor_review' AND reviewed_at IS NULL
                          AND submitted_at <= clock_timestamp()
                          AND submitted_at + interval '24 hours' > clock_timestamp()
                        RETURNING ''' + SUBMISSION_AUDIT_SQL,
                        [json.dumps(updated), json.dumps(names), submission_id, kind, learner_id, activity_id])
                    saved = cur.fetchone()
                    if not saved:
                        return JsonResponse({'error': 'The editing window has closed. Your changes were not saved.'}, status=409)
                    record_submission_row(saved)
                return JsonResponse({'assignmentAnswer': updated.get('assignmentAnswer', ''),
                    'monthlyAssignment': updated.get('monthlyAssignment'),
                    'submissionAttempts': submission_attempts(updated, status, submitted_at, feedback, reviewer, reviewed_at),
                    'assignmentEdit': assignment_edit_state(updated, status, submitted_at, reviewed_at)})
    except DatabaseError:
        logger.exception('Could not amend assignment submission.')
        return JsonResponse({'error': 'Could not save your changes. Please try again.'}, status=502)
