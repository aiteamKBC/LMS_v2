"""Staff-only diagnostics for canonical learner group relationships.

Names are display labels. A retry checks the same
explicit relationship; it must never assign a group by matching a name.
"""
import logging

from django.conf import settings
from django.db import DatabaseError, connections
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt

from login.permissions import require_access

from .active_users import _LIVE_ROW_SQL
from .constants import ACCESS_ENROLMENT
from .models import EnrolmentUser, LearnerProfile

logger = logging.getLogger(__name__)

UNKNOWN, DUPLICATE, NOT_LINKED, NO_GROUP = "unknown", "duplicate", "not-linked", "no-group"


def _text(value):
    return str(value or "").strip()


def _load_groups():
    groups = {}
    with connections["enrolment"].cursor() as cursor:
        cursor.execute(
            "SELECT g.group_id,g.group_name,g.cohort_id,g.programme_id,c.cohort_name,p.name,"
            " (true " + _LIVE_ROW_SQL.format(alias="g") + ") "
            "FROM curriculum.groups g "
            "LEFT JOIN curriculum.cohorts c ON c.cohort_id=g.cohort_id "
            "LEFT JOIN curriculum.programmes p ON p.programme_id=g.programme_id")
        for gid,name,cid,pid,cohort,programme,live in cursor.fetchall():
            groups[gid] = dict(name=_text(name),live=live,cohort_id=cid,programme_id=pid,
                               cohort=_text(cohort),programme=_text(programme))
    return groups


def find_checks(learner_id=None):
    profiles = LearnerProfile.objects.filter(lifecycle_status__iexact="active", enrolment_id__isnull=False)
    if learner_id is not None:
        profiles = profiles.filter(enrolment_id=learner_id)
    profiles = list(profiles.order_by("full_name", "pk").values(
        "enrolment_id", "full_name", "group_id", "cohort_id", "programme_id", "learner_type", "email"))
    if not profiles:
        return []
    groups = _load_groups()
    checks = []
    for profile in profiles:
        group_id = profile['group_id']
        if not group_id:
            continue  # An intentionally unassigned learner is not a failed move.
        group = groups.get(group_id)
        reason = UNKNOWN if not group or not group['live'] else None
        if group and group['live'] and (group['cohort_id'] != profile['cohort_id']
                                      or group['programme_id'] != profile['programme_id']):
            reason = NOT_LINKED
        if reason:
            group = group or {}
            checks.append(dict(learnerId=profile['enrolment_id'],
                learnerName=_text(profile['full_name']) or _text(profile['email']),
                learnerEmail=_text(profile['email']),source=profile['learner_type'],
                programme=group.get('programme',''),cohort=group.get('cohort',''),
                group=group.get('name',group_id),currentGroup=group.get('name',''),reason=reason))
    return checks


def check_after_save(learner_id):
    if not settings.GROUP_CHECKS_ENABLED or not learner_id:
        return None
    try:
        return next(iter(find_checks(learner_id)), None)
    except DatabaseError:
        logger.warning("Could not check the group link for learner %s", learner_id, exc_info=True)
        return None


def _unavailable():
    logger.exception("group_checks: lookup failed")
    return JsonResponse({"error": "Group checks could not be loaded. Please try again."}, status=502)


def _switched_off():
    return JsonResponse({"error": "Group checks are not enabled yet."}, status=503)


@csrf_exempt
@require_access(ACCESS_ENROLMENT)
def group_checks(request):
    if not settings.GROUP_CHECKS_ENABLED:
        return _switched_off()
    if request.method != "GET":
        return JsonResponse({"error": "Method not allowed."}, status=405)
    try:
        checks = find_checks()
    except DatabaseError:
        return _unavailable()
    return JsonResponse({"count": len(checks), "results": checks})


@csrf_exempt
@require_access(ACCESS_ENROLMENT)
def retry_group_check(request, pk):
    """Recheck the explicit assignment after staff correct its relationship."""
    if not settings.GROUP_CHECKS_ENABLED:
        return _switched_off()
    if request.method != "POST":
        return JsonResponse({"error": "Method not allowed."}, status=405)
    try:
        learner = EnrolmentUser.all_learners.filter(pk=pk).first()
        if learner is None:
            return JsonResponse({"error": "Learner not found."}, status=404)
        return JsonResponse({"check": next(iter(find_checks(pk)), None)})
    except DatabaseError:
        return _unavailable()
