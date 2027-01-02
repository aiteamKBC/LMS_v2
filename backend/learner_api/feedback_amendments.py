"""Staff-owned record of every coach feedback text that was later replaced.

It lives inside the submission's existing JSON document, so no column is needed.
It is quality-assurance data: coaches read it, learners only ever receive the
current feedback, and nothing a client posts under this key is trusted.
"""
import hashlib
import json

from django.utils import timezone
from django.utils.dateparse import parse_datetime

FEEDBACK_AMENDMENTS_KEY = 'feedbackAmendments'
REVIEWED_STATUSES = ('accepted', 'partial', 'referred', 'rejected', 'escalated')


def amendments(content):
    rows = content.get(FEEDBACK_AMENDMENTS_KEY) if isinstance(content, dict) else None
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def without_amendments(content):
    return {key: value for key, value in content.items() if key != FEEDBACK_AMENDMENTS_KEY}


def feedback_revision(feedback, reviewed_at, count):
    """Changes whenever anybody re-reviews or edits, so a stale editor is refused."""
    stamp = reviewed_at.isoformat() if hasattr(reviewed_at, 'isoformat') else str(reviewed_at or '')
    return hashlib.sha256(json.dumps([feedback or '', stamp, count]).encode()).hexdigest()[:24]


def moment(value):
    """A stored or database timestamp, or None when it cannot be trusted."""
    if isinstance(value, str):
        try:
            value = parse_datetime(value)
        except ValueError:
            return None
    if not hasattr(value, 'tzinfo'):
        return None
    return timezone.make_aware(value) if timezone.is_naive(value) else value


def feedback_updated_at(content, status, submitted_at):
    """When reviewed work last had its feedback replaced; None if it never was.

    A first review of resubmitted work also replaces older text, but that is a
    new review rather than an update, so replacements of a review that came
    before the current submission are ignored.
    """
    if status not in REVIEWED_STATUSES:
        return None
    submitted = moment(submitted_at)
    edits = [moment(row.get('editedAt')) for row in amendments(content)
             if submitted is None or (moment(row.get('reviewedAt')) or submitted) >= submitted]
    return max((at for at in edits if at), default=None)


def replaced_feedback_sql(feedback, editor):
    """SQL for ``full_submission`` that keeps the text a new decision overwrites.

    Save it in the same transaction as the decision, so neither exists without the other.
    """
    return """CASE WHEN reviewed_at IS NOT NULL AND coalesce(coach_feedback,'')<>''
            AND coach_feedback IS DISTINCT FROM %s::text
        THEN jsonb_set(coalesce(full_submission,'{}'::jsonb), %s::text[],
            coalesce(full_submission->%s::text,'[]'::jsonb) || jsonb_build_array(%s::jsonb || jsonb_build_object(
                'previousFeedback',coach_feedback,'reviewedBy',reviewed_by,
                'reviewedAt',reviewed_at,'status',status)), true)
        ELSE full_submission END""", [
        feedback, [FEEDBACK_AMENDMENTS_KEY], FEEDBACK_AMENDMENTS_KEY,
        json.dumps({'editedAt': timezone.now().isoformat(), 'editedBy': editor, 'reason': 'decision_changed'}),
    ]


def can_edit_feedback(status, reviewed_at, content):
    review = content.get('ksbReview') if isinstance(content, dict) else None
    pending_ksbs = isinstance(review, dict) and review.get('status') == 'pending'
    return bool(reviewed_at and status in REVIEWED_STATUSES and not pending_ksbs)


def feedback_state(content, status, feedback, reviewed_at):
    """What the coach's review page needs to offer an edit and show its history."""
    rows = amendments(content)
    return {
        'canEditFeedback': can_edit_feedback(status, reviewed_at, content),
        'feedbackRevision': feedback_revision(feedback, reviewed_at, len(rows)),
        'feedbackHistory': [{key: row.get(key) or '' for key in
                             ('editedAt', 'editedBy', 'reason', 'previousFeedback')}
                            for row in reversed(rows)],
    }
