"""Errors and the submission a signed-in coach may draft feedback for."""
import logging

from coach_api.shared.api.auth import authenticated_coach_email
from django.db import DatabaseError, connections
from django.http import JsonResponse

logger = logging.getLogger('coach_api.ai_marking')


def _error(message, status, code):
    return JsonResponse({"error": message, "code": code}, status=status)


def _load_scoped_submission(request, submission_id):
    """One submission from this coach's own caseload. Returns ``(submission, error)``.

    Scoped exactly as the read endpoint is: the submission text is the
    learner's personal writing, and generating a draft -- or reading the prompt
    that would mark it -- is still a read of it.

    Shared by the prompt and draft endpoints so they cannot drift apart on who
    is allowed to see whose work.
    """
    from django.db.models.functions import Lower, Trim

    from learner_api.models import LearnerProfile

    from coach_api.marking.infrastructure.queue_sql import (
        MARKING_QUEUE_CANONICAL_OWNER_SQL,
        MARKING_QUEUE_COLUMNS,
    )
    from coach_api.shared.domain.values import normalize_email
    from coach_api.marking.application.serializers import serialize_marking_submission

    owner_email = authenticated_coach_email(request)
    allowed_learner_ids = [
        learner_id
        for learner_id in (
            LearnerProfile.objects.annotate(coach_email_key=Lower(Trim("coach_email")))
            .filter(coach_email_key=normalize_email(owner_email))
            .values_list("id", flat=True)
        )
        if learner_id is not None
    ]
    if not allowed_learner_ids:
        return None, _error("That submission could not be found.", 404, "not_found")

    try:
        with connections["enrolment"].cursor() as cur:
            cur.execute(
                f"""
                select {MARKING_QUEUE_COLUMNS}
                  from "Learner".learning_reflection_submissions
                 where id = %s and learner_id = any(%s)
                   and {MARKING_QUEUE_CANONICAL_OWNER_SQL}
                   and activity_type <> 'extra_activity'
                """,
                [str(submission_id), allowed_learner_ids],
            )
            columns = [column[0] for column in cur.description]
            value = cur.fetchone()
    except DatabaseError as exc:
        logger.exception("Could not load the submission for AI marking.")
        return None, _error(f"Database error: {exc}", 502, "database_error")
    if not value:
        return None, _error("That submission could not be found.", 404, "not_found")

    row = dict(zip(columns, value))
    submission = serialize_marking_submission(row)
    # A monthly report's answers live in its nine-step payload, not the generic
    # reflection columns; carry them so the draft can be written from them.
    from coach_api.marking_parts import monthly_sections

    sections = monthly_sections(row)
    if sections is not None:
        submission["monthlySections"] = sections
    return submission, None
