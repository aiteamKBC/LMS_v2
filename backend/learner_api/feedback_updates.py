"""Coach feedback that changed after the learner first received it.

Feeds the learner's notification bells. Derived on read from the staff-owned
change record, so nothing is stored or sent; the learner is told that feedback
changed and when, never what it used to say or who changed it.
"""
import json
import logging
from datetime import timedelta

from django.db import DatabaseError, connections
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_GET

from login.permissions import learner_self_or_staff
from .feedback_amendments import FEEDBACK_AMENDMENTS_KEY, REVIEWED_STATUSES, feedback_updated_at

log = logging.getLogger(__name__)
KINDS = ('commercial', 'apprenticeship')
WINDOW = timedelta(days=30)
LIMIT = 20


def _rows(value):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return []
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def read_updates(cursor, learner_id, kind, now):
    # Submissions, extra activities included, are stored under the enrolment id.
    cursor.execute('''SELECT id,activity_type,coalesce(nullif(component_ref,\'\'),activity_id),activity_title,
            status,submitted_at,full_submission->%s::text
        FROM "Learner".learning_reflection_submissions
        WHERE learner_id=%s AND learner_kind=%s AND status=ANY(%s) AND reviewed_at IS NOT NULL
          AND jsonb_typeof(full_submission->%s::text)=\'array\' ''',
        [FEEDBACK_AMENDMENTS_KEY, learner_id, kind, list(REVIEWED_STATUSES), FEEDBACK_AMENDMENTS_KEY])
    found = [(identity, activity_type, activity_id, title,
              feedback_updated_at({FEEDBACK_AMENDMENTS_KEY: _rows(rows)}, status, submitted_at))
             for identity, activity_type, activity_id, title, status, submitted_at, rows in cursor.fetchall()]
    recent = sorted((row for row in found if row[4] and row[4] >= now - WINDOW),
                    key=lambda row: row[4], reverse=True)
    return [{'id': str(identity), 'activityType': activity_type, 'activityId': str(activity_id),
             'title': title or '', 'updatedAt': at.isoformat()}
            for identity, activity_type, activity_id, title, at in recent[:LIMIT]]


@require_GET
@learner_self_or_staff(kwarg='pk')
def feedback_updates(request, kind, pk):
    if kind not in KINDS:
        return JsonResponse({'error': 'A valid learner is required.'}, status=400)
    try:
        with connections['enrolment'].cursor() as cursor:
            updates = read_updates(cursor, str(pk), kind, timezone.now())
    except DatabaseError:
        log.exception('Could not load coach feedback updates.')
        return JsonResponse({'error': 'Could not load coach feedback updates.'}, status=503)
    response = JsonResponse({'updates': updates})
    response['Cache-Control'] = 'private, no-store'
    return response
