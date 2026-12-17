"""Coach directory HTTP endpoints."""

from coach_api.shared.infrastructure.databases import get_learner_db_alias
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
    """Read current reviews, bookings and curriculum occurrences for this window."""
    validator = ObjectValidator(request.GET)
    requested_coaches = request.GET.getlist('coach')
    if len(requested_coaches) > 10 or any(not email.strip() or len(email) > 320 for email in requested_coaches):
        validator.error('coach', 'Select at most ten valid coaches.')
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
        from coach_api.identities import coach_identities
        directory = coach_identities(directory_only=True)
        coach_emails = {row.email for row in directory}
        if requested_coaches:
            selected = {email.strip().lower() for email in requested_coaches}
            if not selected.issubset(coach_emails):
                return JsonResponse({'message': 'Coach selection is unavailable.'}, status=403)
            coach_emails = selected
            directory = [row for row in directory if row.email in selected]
        if not coach_emails:
            return JsonResponse({"calendars": [], "missingCoaches": []})

        from coach_api.services.dashboard.current import load_profiles
        from coach_api.services.dashboard.calendar import calendars
        profiles = load_profiles(coach_emails, plans=False)
        names = {row.email: row.username for row in directory}
        current = calendars(names, profiles, start=start_date, end=end_date, bounded_imports=True)
    except DatabaseError:
        logger.exception("coach_directory_calendar_failed")
        return coach_error(
            request,
            code="database_unavailable",
            message="Unable to load the all-coaches calendar.",
            status=503,
        )

    refreshed = timezone.now().isoformat()
    return JsonResponse({
        'calendars': [{'email': email, 'events': current[email]['events'], 'refreshedAt': refreshed}
                      for email in sorted(coach_emails)],
        'missingCoaches': sorted(email for email, data in current.items()
                                if any(issue.get('code') == 'aptem_reviews_unavailable'
                                       for issue in data['reviewGenerationIssues'])),
    })


@require_access(ACCESS_SUPER_ADMIN)
@require_GET
def coach_directory(request):
    """The accounts holding Coach access, for the admin's coach-workspace picker.

    Gated on ``ACCESS_SUPER_ADMIN`` rather than ``ACCESS_COACH`` because this is
    the one coach route where that grant is the requirement and not a bypass: a
    coach has no reason to enumerate their colleagues' caseloads.
    """
    include_performance = request.GET.get('includePerformance', '1')
    performance_section = request.GET.get('performanceSection', 'all')
    requested_coaches = request.GET.getlist('coach')
    if include_performance not in {'0', '1'} or performance_section not in {'all', 'reviews', 'otjh', 'attendance'} or (
        performance_section != 'all' and (include_performance == '0' or not requested_coaches)
    ) or len(requested_coaches) > 10 or any(
        not email.strip() or len(email) > 320 for email in requested_coaches
    ):
        return JsonResponse({'message': 'Invalid coach directory selection.'}, status=400)

    try:
        from coach_api.directory_roster import directory_staff_rows
        staff_rows = directory_staff_rows(get_learner_db_alias())
    except DatabaseError:
        logger.exception("coach_directory_staff_lookup_failed")
        return coach_error(
            request,
            code="database_unavailable",
            message="Unable to load the coach directory.",
            status=503,
        )

    emails = {row["staff_email_key"] for row in staff_rows if row["staff_email_key"]}
    if requested_coaches:
        selected = {email.strip().lower() for email in requested_coaches}
        if not selected.issubset(emails):
            return JsonResponse({'message': 'Coach selection is unavailable.'}, status=403)
        emails = selected
        staff_rows = [row for row in staff_rows if row['staff_email_key'] in selected]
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
        performance = (coach_performance_metrics_by_coach(emails) if performance_section == 'all'
                       else coach_performance_metrics_by_coach(emails, metric=performance_section)) if include_performance == '1' else {}
        performance_available = include_performance == '1'
    except DatabaseError:
        logger.exception("coach_directory_performance_metrics_failed")
        performance = {}
        performance_available = False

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
            "performanceAvailable": performance_available,
        }
    )
