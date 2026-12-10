"""Concrete read capabilities for the daily/monthly register, with no write API."""
from datetime import datetime, time

from django.db import router
from django.utils import timezone

from curriculum_api.attendance.infrastructure.profile_identity import aptem_ids_by_profile
from curriculum_api.attendance.infrastructure.recorded_outcomes import apply_recorded_outcomes
from curriculum_api.models import (
    INACTIVE_STATUSES, LiveSession, LiveSessionLearnerAttendance,
    LiveSessionOccurrence, ModuleAuthoringModule,
)
from curriculum_api.attendance.application.parallel_attendance_register import saved_parallel_links
from curriculum_api.session_results_policy import instant


def database():
    return router.db_for_read(LiveSessionLearnerAttendance) or "default"


def local_date(value):
    moment = instant(value)
    return timezone.localtime(moment).date() if moment else None


def day_sessions(database, module_catalogue_id):
    session_query = LiveSession.objects.using(database).filter(status="active")
    if module_catalogue_id:
        session_query = session_query.filter(module_catalogue_id=module_catalogue_id)
    return list(session_query.values("id", "module_catalogue_id"))


def day_occurrences(database, module_by_live_session):
    return list(
        LiveSessionOccurrence.objects.using(database)
        .filter(live_session_id__in=module_by_live_session)
        .exclude(status__in=["cancelled", "deleted"])
        .values("id", "live_session_id", "scheduled_start", "scheduled_end")
    )


def register_rows(database, occurrence_ids, module_ids):
    return list(
        LiveSessionLearnerAttendance.objects.using(database)
        .filter(occurrence_id__in=occurrence_ids, module_catalogue_id__in=module_ids)
        .values("id", "occurrence_id", "module_catalogue_id", "learner_profile_id", "attendance_status")
    )


def group_module_ids(database, group_id):
    return list(
        ModuleAuthoringModule.objects.using(database)
        .filter(group_id=group_id).exclude(status__in=INACTIVE_STATUSES)
        .values_list("module_catalogue_id", flat=True)
    )


def month_sessions(database, requested_module_ids):
    session_query = LiveSession.objects.using(database).filter(
        module_catalogue_id__in=requested_module_ids,
    ).exclude(status__in=["cancelled", "deleted", "failed", "superseded"])
    return list(session_query.values("id", "module_catalogue_id", "module_title", "repeat_pattern"))


def month_occurrences(database, session_ids, first, following):
    zone = timezone.get_current_timezone()
    start = timezone.make_aware(datetime.combine(first, time.min), zone)
    end = timezone.make_aware(datetime.combine(following, time.min), zone)
    return list(
        LiveSessionOccurrence.objects.using(database)
        .filter(live_session_id__in=session_ids, scheduled_start__gte=start, scheduled_start__lt=end)
        .exclude(status__in=["cancelled", "canceled", "deleted", "failed", "superseded"])
        .values("id", "live_session_id", "scheduled_start", "scheduled_end", "session_number")
    )
