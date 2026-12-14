"""Coach directory HTTP endpoints."""

from coach_api.directory.application.performance import caseload_counts_by_coach
from coach_api.directory.application.performance import coach_performance_metrics_by_coach
from coach_api.errors import coach_error
from coach_api.shared.domain.values import clean_text
from coach_api.shared.infrastructure.log import logger
from coach_api.validation import ObjectValidator
from coach_api.validation import ValidationError
from coach_api.validation import validation_error_response
from datetime import datetime
from django.db import DatabaseError
from django.db import connections
from django.db import router
from django.db.models.functions import Lower
from django.db.models.functions import Trim
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_GET
from learner_api.constants import ACCESS_COACH
from learner_api.constants import ACCESS_SUPER_ADMIN
from learner_api.models import StaffUser
from login.permissions import require_access
import json


@require_access(ACCESS_SUPER_ADMIN)
@require_GET
def coach_directory_calendar(request):
    """Read the overview preview, filling bookings outside its stored window.

    The overview used to call the full timetable endpoint once per coach. Each
    call rebuilds live sessions and review schedules from Curriculum, so the
    page waited for the slowest of twenty-plus expensive requests. The shared
    read models hold a bounded preview; filter their JSON in PostgreSQL, then
    use the normal timetable read only for coaches with missing bookings.
    """
    validator = ObjectValidator(request.GET)
    start_date = validator.iso_date("start")
    end_date = validator.iso_date("end")
    if start_date is None:
        validator.error("start", "Start date is required.")
    if end_date is None:
        validator.error("end", "End date is required.")
    if start_date and end_date:
        if start_date > end_date:
            validator.error("end", "Must be on or after start.")
        elif (end_date - start_date).days > 31:
            validator.error("end", "Calendar range cannot exceed 31 days.")
    try:
        validator.check()
    except ValidationError as exc:
        return validation_error_response(exc)

    try:
        coach_emails = {
            clean_text(value).casefold()
            for value in StaffUser.objects.annotate(
                staff_access_key=Lower(Trim("access")),
            )
            .filter(staff_access_key=ACCESS_COACH)
            .values_list("email", flat=True)
            if clean_text(value)
        }
        if not coach_emails:
            return JsonResponse({"calendars": [], "missingCoaches": []})

        from coach_api.read_model import MODEL_KEY, SCOPE_TYPE
        from coach_api.services.dashboard.service import CoachDashboardService
        from read_models.models import ReadModel

        table = '"platform_read_models"'
        database = router.db_for_read(ReadModel)
        sql = f"""
            WITH selected AS (
                SELECT lower(trim(scope_id)) AS email, payload, refreshed_at
                  FROM {table}
                 WHERE model_key = %s AND scope_type = %s AND schema_version = %s
                   AND status = 'ready' AND lower(trim(scope_id)) = ANY(%s)
            ), event_rows AS (
                SELECT selected.email,
                       selected.refreshed_at,
                       event,
                       CASE
                         WHEN coalesce(
                             event->>'scheduledDate', event->>'date', event->>'targetDate', ''
                         ) ~ '^[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}'
                         THEN substring(coalesce(
                             event->>'scheduledDate', event->>'date', event->>'targetDate'
                         ) FROM 1 FOR 10)::date
                       END AS event_date
                  FROM selected
                  LEFT JOIN LATERAL jsonb_array_elements(
                      coalesce(selected.payload->'meetings'->'events', '[]'::jsonb)
                  ) AS event ON TRUE
            )
            SELECT email, refreshed_at, event
              FROM event_rows
             WHERE event IS NULL OR event_date BETWEEN %s AND %s
             ORDER BY email, event_date,
                      coalesce(event->>'scheduledTime', '99:99'),
                      coalesce(event->>'learner', event->>'title', '')
        """
        with connections[database].cursor() as cursor:
            cursor.execute(sql, [
                MODEL_KEY, SCOPE_TYPE, CoachDashboardService.SCHEMA_VERSION,
                sorted(coach_emails), start_date, end_date,
            ])
            rows = cursor.fetchall()
        from coach_api.directory_calendar import read_missing_bookings
        current_bookings = read_missing_bookings(coach_emails, rows, start_date, end_date)
    except DatabaseError:
        logger.exception("coach_directory_calendar_failed")
        return coach_error(
            request,
            code="database_unavailable",
            message="Unable to load the all-coaches calendar.",
            status=503,
        )

    events_by_email: dict[str, list[dict]] = {email: [] for email in coach_emails}
    refreshed_by_email: dict[str, datetime] = {}
    for email, refreshed_at, event in rows:
        if event is None:
            refreshed_by_email[email] = refreshed_at
            continue
        if isinstance(event, str):
            try:
                event = json.loads(event)
            except (TypeError, ValueError):
                continue
        if not isinstance(event, dict):
            continue
        events_by_email.setdefault(email, []).append(event)
        refreshed_by_email[email] = refreshed_at

    # The LEFT LATERAL row above also represents a ready model with no events,
    # so a second read-model query is unnecessary.
    read_model_emails = set(refreshed_by_email)
    for email, events in current_bookings.items():
        # The bulk fallback contains only identities absent from the preview,
        # so merge it rather than replacing the other coaching/review rows.
        # Identity-based replacement also protects callers/tests passing a
        # stale preview row with the same key as the fresher durable booking.
        merged: dict[str, dict] = {}
        anonymous: list[dict] = []
        for event in [*events_by_email[email], *events]:
            identity = clean_text(
                event.get('eventKey') or event.get('calendarEventKey')
                or event.get('calendarEventId') or event.get('operationId')
            )
            if identity:
                merged[identity] = event
            else:
                anonymous.append(event)
        events_by_email[email] = sorted([*merged.values(), *anonymous], key=lambda event: (
            event.get('scheduledDate') or event.get('date') or event.get('targetDate') or '',
            event.get('scheduledTime') or '', event.get('eventKey') or '',
        ))
        refreshed_by_email[email] = timezone.now()
        read_model_emails.add(email)
    return JsonResponse({
        "calendars": [
            {
                "email": email,
                "events": events_by_email[email],
                "refreshedAt": (
                    refreshed_by_email[email].isoformat()
                    if email in refreshed_by_email else None
                ),
            }
            for email in sorted(coach_emails)
            if email in read_model_emails
        ],
        "missingCoaches": sorted(coach_emails - read_model_emails),
    })


@require_access(ACCESS_SUPER_ADMIN)
@require_GET
def coach_directory(request):
    """The accounts holding Coach access, for the admin's coach-workspace picker.

    Gated on ``ACCESS_SUPER_ADMIN`` rather than ``ACCESS_COACH`` because this is
    the one coach route where that grant is the requirement and not a bypass: a
    coach has no reason to enumerate their colleagues' caseloads.
    """
    try:
        staff_rows = list(
            StaffUser.objects.annotate(
                staff_email_key=Lower(Trim("email")),
                staff_access_key=Lower(Trim("access")),
            )
            .filter(staff_access_key=ACCESS_COACH)
            .values("id", "username", "email", "staff_email_key")
            .order_by("username", "id")
        )
    except DatabaseError:
        logger.exception("coach_directory_staff_lookup_failed")
        return coach_error(
            request,
            code="database_unavailable",
            message="Unable to load the coach directory.",
            status=503,
        )

    emails = {row["staff_email_key"] for row in staff_rows if row["staff_email_key"]}
    counts_available = True
    try:
        counts = caseload_counts_by_coach(emails)
    except DatabaseError:
        # The list itself is still worth serving: a caseload database that is
        # down must not hide which accounts hold Coach access.
        logger.exception("coach_directory_caseload_counts_failed")
        counts_available = False
        counts = {}

    try:
        performance = coach_performance_metrics_by_coach(emails)
    except DatabaseError:
        logger.exception("coach_directory_performance_metrics_failed")
        performance = {}

    coaches: list[dict] = []
    seen: set[str] = set()
    for row in staff_rows:
        email = row["staff_email_key"]
        # An address is what every coach-scoped query is keyed by, so a staff row
        # without one cannot open a workspace and is left out rather than shown
        # as a card that loads nothing.
        if not email or email in seen:
            continue
        seen.add(email)
        bucket = counts.get(email, {})
        coaches.append(
            {
                "id": row["id"],
                "name": clean_text(row["username"]) or email,
                "email": email,
                "caseloadCount": bucket.get("total", 0),
                "activeLearnerCount": bucket.get("active", 0),
                "performance": performance.get(email),
            }
        )

    return JsonResponse(
        {
            "coaches": coaches,
            "count": len(coaches),
            "caseloadCountsAvailable": counts_available,
        }
    )
