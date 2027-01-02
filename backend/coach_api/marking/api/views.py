"""Marking queue HTTP endpoint."""

from coach_api.auth import attributed_write_view
from coach_api.auth import authenticated_coach_email
from coach_api.auth import coach_access_required
from coach_api.auth import is_coach_view_as
from coach_api.caseload.infrastructure.profiles import fetch_owner_name
from coach_api.errors import coach_error
from coach_api.feedback_format import feedback_plain_text
from coach_api.feedback_format import sanitize_feedback
from coach_api.marking.application.serializers import empty_marking_queue_response
from coach_api.marking.application.serializers import serialize_marking_submission
from coach_api.marking.domain.activity_types import ASSIGNMENT_ACTIVITY_TYPES
from coach_api.marking.domain.rules import MARKING_FEEDBACK_MAX_LENGTH
from coach_api.marking.domain.rules import MARKING_KINDS
from coach_api.marking.domain.rules import MARKING_OVERDUE_DAYS
from coach_api.marking.infrastructure.queue_sql import MARKING_QUEUE_CANONICAL_OWNER_SQL
from coach_api.marking.infrastructure.queue_sql import MARKING_QUEUE_COLUMNS
from coach_api.marking.infrastructure.queue_sql import MARKING_QUEUE_EXCLUDE_DRAFTS_SQL
from coach_api.marking.infrastructure.queue_sql import MARKING_AUDIT_SQL
from coach_api.marking.infrastructure.queue_sql import MARKING_LEARNER_NAME_SQL
from coach_api.marking.infrastructure.queue_sql import MARKING_QUEUE_LEARNER_NAME_SQL
from coach_api.shared.api.requests import parse_json_body
from coach_api.shared.domain.values import clean_text
from coach_api.shared.domain.values import normalize_email
from coach_api.shared.infrastructure.log import logger
from coach_api.validation import ObjectValidator
from coach_api.validation import ValidationError
from coach_api.validation import validation_error_response
from datetime import timedelta
from django.db import DatabaseError
from django.db import connections, transaction
from coach_api.feedback_edit import EDIT_ACTION, archive_replaced_feedback, save_feedback_edit
from learner_api.assignment_attempts import document
from learner_api.feedback_amendments import feedback_state
from django.db.models.functions import Lower
from django.db.models.functions import Trim
from django.http import JsonResponse
from django.utils import timezone
from learner_api.models import LearnerProfile
from learner_api.submission_audit import SUBMISSION_AUDIT_COLUMNS
from learner_api.submission_audit import SUBMISSION_AUDIT_SQL
from learner_api.submission_audit import record_submission_row


@coach_access_required
@attributed_write_view
def coach_marking_queue(request, submission_id=None):
    """List and review complete reflections, scoped and paged in PostgreSQL."""
    from learner_api.reflection_ksbs import PENDING_KSB_REVIEW_SQL, KsbReviewError
    owner_email = authenticated_coach_email(request)
    requested_owner = normalize_email(owner_email)
    # Reflection ownership is the canonical learner profile id. Enrolment ids
    # remain route/source identities and must not be compared with this FK.
    allowed_owner_rows = list(
            LearnerProfile.objects.annotate(coach_email_key=Lower(Trim("coach_email")))
            .filter(coach_email_key=requested_owner)
            .values_list("id", "enrolment_id", "learner_type")
    )
    # Normalize both tuple projections and flat-id adapters before applying the
    # canonical owner filter; real queryset rows carry all three fields.
    allowed_owners = [owner if isinstance(owner, (tuple, list)) else (owner, None, None)
                      for owner in allowed_owner_rows]
    allowed_learner_ids = [owner[0] for owner in allowed_owners if owner[0] is not None]

    if submission_id is not None:
        if request.method == "GET":
            if not allowed_learner_ids:
                return JsonResponse({"detail": "Submission not found."}, status=404)
            try:
                with connections["enrolment"].cursor() as cur:
                    cur.execute(
                        f"""
                        select {MARKING_QUEUE_COLUMNS}
                          from "Learner".learning_reflection_submissions
                         where id = %s and learner_id = any(%s)
                           and {MARKING_QUEUE_CANONICAL_OWNER_SQL}
                           and {MARKING_QUEUE_EXCLUDE_DRAFTS_SQL}
                        """,
                        [str(submission_id), allowed_learner_ids],
                    )
                    columns = [column[0] for column in cur.description]
                    value = cur.fetchone()
            except DatabaseError:
                logger.exception("Could not load Coach marking submission.")
                return coach_error(
                    request,
                    code="marking_queue_unavailable",
                    message="Could not load the marking submission.",
                    status=502,
                )
            if not value:
                return JsonResponse({"detail": "Submission not found."}, status=404)
            from coach_api.ksb_review import detail_context
            from coach_api.marking_parts import monthly_sections

            row = dict(zip(columns, value))
            try:
                item = detail_context(serialize_marking_submission(row))
                item.update(feedback_state(document(row["full_submission"]), row["status"],
                                           row["coach_feedback"], row["reviewed_at"]))
                # A monthly report is reviewed in two tabs (steps 2-4, steps 5-8);
                # the step content for both travels with the detail only.
                sections = monthly_sections(row)
                if sections is not None:
                    item["monthlySections"] = sections
            except KsbReviewError as exc:
                return JsonResponse({'detail': str(exc)}, status=exc.status)
            except DatabaseError:
                return JsonResponse({'detail': 'The programme KSB list could not be loaded. Please retry.'}, status=503)
            return JsonResponse({"item": item})

        if request.method not in {"PATCH", "POST"}:
            return JsonResponse({"detail": "Method not allowed."}, status=405)
        try:
            payload = parse_json_body(request)
            if payload.get('action') == 'review_ksbs':
                from coach_api.ksb_review import save_review
                return save_review(request, submission_id, allowed_learner_ids, payload)
            if payload.get('action') == EDIT_ACTION:
                return save_feedback_edit(request, submission_id, allowed_learner_ids, payload)
            validator = ObjectValidator(payload)
            decision = validator.text(
                "decision",
                required=True,
                lower=True,
                choices={"accepted", "partial", "referred", "escalated", "rejected"},
            )
            # 4000 was sized for a hand-typed note. An AI-assisted draft is
            # written to the marking policy's own brief -- 1000 to 1200 words,
            # so 6000-7500 characters -- and was rejected with a bare 400 the
            # moment a coach tried to save one. The column itself is unbounded
            # text; this ceiling only exists to stop something absurd being
            # posted, so it is raised to clear a full draft with room to edit.
            feedback = validator.text("feedback", max_length=MARKING_FEEDBACK_MAX_LENGTH)
            feedback = sanitize_feedback(feedback)
            reviewed_by = validator.text("reviewedBy", max_length=255, default="Progress Coach") or "Progress Coach"
            # A super-admin marking from inside a coach's workspace is recorded
            # as themselves, not as the coach: "Demo Admin (for Test Coach)".
            # The client sends the coach's name because that is whose workspace
            # is open, so the correction has to happen here, where the real
            # actor is known. Without it the audit trail would show a coach
            # accepting work they never saw.
            if is_coach_view_as(request):
                admin = getattr(request, "coach_view_as_admin", None)
                admin_name = clean_text(
                    getattr(admin, "username", "") or getattr(admin, "email", "")
                ) or "Administrator"
                reviewed_by = f"{admin_name} (for {reviewed_by})"[:255]
            if decision and decision != "accepted" and not feedback_plain_text(feedback):
                validator.error("feedback", "Feedback is required for this decision.")
            validator.check()
        except ValidationError as exc:
            return validation_error_response(exc)

        try:
            with transaction.atomic(using="enrolment"), connections["enrolment"].cursor() as cur:
                archive_replaced_feedback(cur, request, submission_id, allowed_learner_ids, feedback, PENDING_KSB_REVIEW_SQL)
                cur.execute(
                    """
                    update "Learner"."learning_reflection_submissions"
                    set status = %s, coach_feedback = %s, reviewed_by = %s, reviewed_at = %s
                    where id = %s and learner_id = any(%s)
                      and """ + MARKING_QUEUE_CANONICAL_OWNER_SQL + """
                      and not (""" + PENDING_KSB_REVIEW_SQL + """)
                      and """ + MARKING_QUEUE_EXCLUDE_DRAFTS_SQL + """
                    returning """ + MARKING_AUDIT_SQL + """
                    """,
                    [decision, feedback, reviewed_by, timezone.now(), str(submission_id), allowed_learner_ids],
                )
                updated = cur.fetchone()
        except DatabaseError:
            logger.exception("Could not update Coach marking submission.")
            return coach_error(
                request,
                code="marking_queue_unavailable",
                message="Could not update the marking submission.",
                status=502,
            )
        if not updated:
            return JsonResponse({"detail": "Submission not found."}, status=404)

        # Recorded here rather than by a signal: this is a raw UPDATE on the
        # `enrolment` connection, so no `post_save` fires and the Audit Trail
        # would otherwise show a coach's marking decisions as never having
        # happened. Best-effort by construction -- the helper swallows its own
        # failures -- because a decision that was saved must not be rolled back
        # by a history write that was not.
        record_submission_row(updated)
        row = dict(zip(SUBMISSION_AUDIT_COLUMNS, updated))

        # The learner's accepted/rejected counts are recomputed from the
        # submissions, so they always agree with what a coach has actually
        # decided -- including after a decision is changed. Best-effort: a
        # counter that could not be written must not fail a saved decision.
        from learner_api.marking_tally import refresh_tally_for_submission

        refresh_tally_for_submission(row["learner_kind"], row["learner_id"])

        return JsonResponse({
            "id": str(row["id"]),
            "status": row["status"],
            "reviewedAt": row["reviewed_at"].isoformat() if row["reviewed_at"] else None,
        })

    if request.method != "GET":
        return JsonResponse({"detail": "Method not allowed."}, status=405)

    query_validator = ObjectValidator(request.GET)
    page = query_validator.integer("page", default=1, minimum=1)
    requested_page_size = query_validator.integer("page_size", default=25, minimum=1)
    status_filter = clean_text(request.GET.get("status")).lower()
    # Which kind of marking the coach is working through. An assignment is
    # assessed as a work product; everything else is validated through the
    # learner's reflection. Applied to the summary as well as the rows, so the
    # status counts describe the kind on screen rather than the whole queue.
    kind_filter = clean_text(request.GET.get("kind")).lower()
    status_groups = {
        "pending": ["submitted_for_tutor_review", "escalated"],
        "overdue": ["submitted_for_tutor_review"],
        "accepted": ["accepted", "partial"],
        "referred": ["referred", "rejected"],
        "all": [],
    }
    valid_database_statuses = {
        "submitted_for_tutor_review", "accepted", "partial", "referred",
        "escalated", "rejected",
    }
    if status_filter and status_filter not in status_groups and status_filter not in valid_database_statuses:
        query_validator.error("status", "Select a valid marking status.")
    if kind_filter and kind_filter not in MARKING_KINDS:
        query_validator.error("kind", "Select a valid marking kind.")
    date_from = query_validator.iso_date("date_from")
    date_to = query_validator.iso_date("date_to")
    if date_from and date_to and date_from > date_to:
        query_validator.error("date_to", "Must be on or after date_from.")
    learner_filter = query_validator.text("learner", max_length=128)
    # Dashboard links use the canonical profile ID. Keep the separately named
    # legacy enrolment filter for existing API callers; never guess namespaces.
    learner_profile_filter = query_validator.integer("learnerId", minimum=1)
    search_filter = query_validator.text("search", max_length=200)
    try:
        query_validator.check()
    except ValidationError as exc:
        return validation_error_response(exc)
    page_size = min(requested_page_size, 100)
    if not allowed_learner_ids:
        return empty_marking_queue_response(owner_email, page=page, page_size=page_size)
    if learner_profile_filter is not None and learner_profile_filter not in allowed_learner_ids:
        return empty_marking_queue_response(owner_email, page=page, page_size=page_size)

    base_clauses = ["learner_id = any(%s)", MARKING_QUEUE_CANONICAL_OWNER_SQL,
                    MARKING_QUEUE_EXCLUDE_DRAFTS_SQL]
    base_params = [allowed_learner_ids]
    if learner_profile_filter is not None:
        base_clauses.append("learner_id = %s")
        base_params.append(learner_profile_filter)
    if learner_filter:
        selected = [owner for owner in allowed_owners if str(owner[1]) == learner_filter]
        if len(selected) != 1:
            base_clauses.append("false")
        else:
            base_clauses.extend(["learner_id = %s", "learner_kind = %s"])
            base_params.extend([selected[0][0], selected[0][2]])
    if date_from:
        base_clauses.append("submitted_at >= %s")
        base_params.append(date_from)
    if date_to:
        base_clauses.append("submitted_at < %s")
        base_params.append(date_to + timedelta(days=1))
    if search_filter:
        base_clauses.append(
            f"({MARKING_LEARNER_NAME_SQL} ilike %s or activity_title ilike %s or module_title ilike %s or week_title ilike %s)"
        )
        search_pattern = f"%{search_filter}%"
        base_params.extend([search_pattern] * 4)

    # Snapshot before narrowing: the kind tabs each show their own total, so
    # they cannot be counted under a WHERE that has already picked one kind.
    kind_scope_clauses = list(base_clauses)
    kind_scope_params = list(base_params)

    if kind_filter == "assignment":
        base_clauses.append("lower(btrim(activity_type)) = any(%s)")
        base_params.append(list(ASSIGNMENT_ACTIVITY_TYPES))
    elif kind_filter == "reflection":
        base_clauses.append("lower(btrim(activity_type)) <> all(%s)")
        base_params.append(list(ASSIGNMENT_ACTIVITY_TYPES))

    item_clauses = list(base_clauses)
    item_params = list(base_params)
    if status_filter and status_filter != "all":
        statuses = status_groups.get(status_filter, [status_filter])
        if status_filter == 'pending':
            item_clauses.append(f"(status = any(%s) OR ({PENDING_KSB_REVIEW_SQL}))")
        else:
            item_clauses.append(f"(status = any(%s) AND NOT ({PENDING_KSB_REVIEW_SQL}))")
        item_params.append(statuses)
    overdue_before = timezone.now() - timedelta(days=MARKING_OVERDUE_DAYS)
    if status_filter == "overdue":
        item_clauses.append("submitted_at <= %s")
        item_params.append(overdue_before)

    base_where = " and ".join(base_clauses)
    item_where = " and ".join(item_clauses)
    offset = (page - 1) * page_size
    try:
        with connections["enrolment"].cursor() as cur:
            cur.execute(
                f"""
                select count(*) as total_items,
                       count(distinct (learner_kind, learner_id)) as active_learners,
                       count(*) filter (where status in ('submitted_for_tutor_review', 'escalated') OR ({PENDING_KSB_REVIEW_SQL})) as pending_items,
                       count(*) filter (where status in ('accepted', 'partial') AND NOT ({PENDING_KSB_REVIEW_SQL})) as accepted_items,
                       count(*) filter (where status in ('referred', 'rejected')) as referred_items,
                       count(*) filter (
                           where status = 'submitted_for_tutor_review' and submitted_at <= %s
                       ) as overdue_items,
                       min(submitted_at) filter (
                           where status in ('submitted_for_tutor_review', 'escalated') OR ({PENDING_KSB_REVIEW_SQL})
                       ) as oldest_submission
                  from "Learner".learning_reflection_submissions
                 where {base_where}
                """,
                [overdue_before, *base_params],
            )
            summary_row = cur.fetchone()
            # Both kinds, over everything this coach can see -- so switching
            # tabs never changes the number on the tab you are switching from.
            cur.execute(
                f"""
                select count(*) filter (
                           where lower(btrim(activity_type)) = any(%s)
                       ) as assignment_items,
                       count(*) filter (
                           where lower(btrim(activity_type)) <> all(%s)
                       ) as reflection_items
                  from "Learner".learning_reflection_submissions
                 where {" and ".join(kind_scope_clauses)}
                """,
                [list(ASSIGNMENT_ACTIVITY_TYPES), list(ASSIGNMENT_ACTIVITY_TYPES), *kind_scope_params],
            )
            kind_row = cur.fetchone()
            cur.execute(
                f'select count(*) from "Learner".learning_reflection_submissions where {item_where}',
                item_params,
            )
            filtered_total = cur.fetchone()[0]
            cur.execute(
                f"""
                select {MARKING_QUEUE_COLUMNS}
                  from "Learner".learning_reflection_submissions
                 where {item_where}
                 order by case when status = 'submitted_for_tutor_review' OR ({PENDING_KSB_REVIEW_SQL}) then 0 else 1 end,
                          submitted_at asc, id asc
                 limit %s offset %s
                """,
                [*item_params, page_size, offset],
            )
            columns = [column[0] for column in cur.description]
            rows = [dict(zip(columns, row)) for row in cur.fetchall()]
    except DatabaseError:
        logger.exception("Could not load Coach marking queue.")
        return coach_error(
            request,
            code="marking_queue_unavailable",
            message="Could not load the marking queue.",
            status=502,
        )
    now = timezone.now()
    items = [serialize_marking_submission(row, now=now) for row in rows]
    total_items, active_learners, pending_items, accepted_items, referred_items, overdue_items, oldest = summary_row
    total_pages = (filtered_total + page_size - 1) // page_size if filtered_total else 0
    return JsonResponse({
        "owner": {"name": fetch_owner_name(owner_email), "email": owner_email},
        "summary": {
            "totalItems": total_items,
            "activeLearners": active_learners,
            "pendingItems": pending_items,
            "acceptedItems": accepted_items,
            "referredItems": referred_items,
            "overdueItems": overdue_items,
            # Both kinds, always -- see the kind_row query above.
            "assignmentItems": kind_row[0] if kind_row else 0,
            "reflectionItems": kind_row[1] if kind_row else 0,
            "oldestSubmission": oldest.strftime("%d/%m/%Y %H:%M") if oldest else "--",
            "overdueThresholdDays": MARKING_OVERDUE_DAYS,
        },
        "pagination": {
            "page": page,
            "pageSize": page_size,
            "totalItems": filtered_total,
            "totalPages": total_pages,
            "hasNext": page < total_pages,
            "hasPrevious": page > 1,
        },
        "items": items,
    })
