"""Learners whose recorded group could not be matched to a curriculum group.

    GET  /learner_api/group-checks/             -> {count, results: [check]}
    POST /learner_api/group-checks/<id>/retry/  -> {check: check | null}

When a learner moves, their new group is saved as a name and then matched to one
live curriculum group (active_users.mirror_learner_placement). If that fails the
learner keeps their previous group link, so they stay in that group's chat and
see no change. Staff are told instead: on the save itself, and in this list.

Nothing is stored. A check is worked out from the records as they stand, so it
appears for moves made before this existed and disappears once the group is
fixed, whichever screen fixed it. Staff only; nothing here contacts a learner.

Off until GROUP_CHECKS_ENABLED is set: saves then behave exactly as before.
"""
import logging

from django.conf import settings
from django.db import DatabaseError, connections
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt

from login.permissions import require_access

from .active_users import _LIVE_ROW_SQL, mirror_learner_placement
from .constants import ACCESS_ENROLMENT
from .models import EnrolmentUser, LearnerProfile

logger = logging.getLogger(__name__)

UNKNOWN, DUPLICATE, NOT_LINKED, NO_GROUP = "unknown", "duplicate", "not-linked", "no-group"


def _text(value):
    return str(value or "").strip()


def _key(value):
    return _text(value).lower()


def _load_groups():
    """Every curriculum group by id, with each name it is known by.

    A cohort or programme rename may not have reached the copy on the group row,
    so the owning record's name counts too.
    """
    groups = {}
    with connections["enrolment"].cursor() as cursor:
        cursor.execute(
            "SELECT btrim(g.group_id), g.group_name, g.cohort_name, c.cohort_name, "
            "       g.programme_name, p.name, (true " + _LIVE_ROW_SQL.format(alias="g") + ") "
            "  FROM curriculum.groups g "
            "  LEFT JOIN curriculum.cohorts c ON c.cohort_id = g.cohort_id "
            "  LEFT JOIN curriculum.programmes p ON p.programme_id = g.programme_id "
            " WHERE coalesce(btrim(g.group_id), '') <> ''"
        )
        for group_id, name, cohort, cohort_now, programme, programme_now, live in cursor.fetchall():
            group = groups.setdefault(group_id, {
                "name": _text(name), "live": live, "cohorts": set(), "programmes": set()})
            group["cohorts"] |= {_key(cohort), _key(cohort_now)} - {""}
            group["programmes"] |= {_key(programme), _key(programme_now)} - {""}
    return groups


def _fits(group, name, cohort, programme):
    """Whether a live group is the one these names describe. A blank says nothing."""
    return (
        group["live"] and _key(group["name"]) == _key(name)
        and (not _key(cohort) or not group["cohorts"] or _key(cohort) in group["cohorts"])
        and (not _key(programme) or not group["programmes"] or _key(programme) in group["programmes"])
    )


def _reason(name, cohort, programme, group_id, groups):
    """Why this learner needs checking, or None when their group is settled."""
    if not name:
        # Never placed is not a failed move; a link left behind by one is.
        return NO_GROUP if group_id else None
    if group_id in groups and _fits(groups[group_id], name, cohort, programme):
        return None
    matches = sum(_fits(group, name, cohort, programme) for group in groups.values())
    return UNKNOWN if not matches else NOT_LINKED if matches == 1 else DUPLICATE


def find_checks(learner_id=None):
    profiles = LearnerProfile.objects.filter(lifecycle_status="active", enrolment_id__isnull=False)
    learners = EnrolmentUser.all_learners.all()
    if learner_id is not None:
        profiles, learners = profiles.filter(enrolment_id=learner_id), learners.filter(pk=learner_id)
    profiles = list(profiles.order_by("full_name", "pk").values("enrolment_id", "full_name", "group_id"))
    if not profiles:
        return []
    # The enrolment row is what staff edit, so it holds the group they meant.
    learners = {row["pk"]: row for row in learners.values(
        "pk", "email", "learner_type", "programme", "cohort", "group")}
    groups = _load_groups()
    checks = {}
    for profile in profiles:
        learner = learners.get(profile["enrolment_id"])
        if learner is None or learner["pk"] in checks:
            continue
        name, cohort, programme = (_text(learner[field]) for field in ("group", "cohort", "programme"))
        group_id = _text(profile["group_id"])
        reason = _reason(name, cohort, programme, group_id, groups)
        if reason:
            checks[learner["pk"]] = {
                "learnerId": learner["pk"],
                "learnerName": _text(profile["full_name"]) or _text(learner["email"]),
                "learnerEmail": _text(learner["email"]),
                "source": "commercial" if _key(learner["learner_type"]) == "commercial" else "apprenticeship",
                "programme": programme, "cohort": cohort, "group": name,
                # Where the learner still is. Blank when they have no group chat at all.
                "currentGroup": groups.get(group_id, {}).get("name", ""),
                "reason": reason,
            }
    return list(checks.values())


def check_after_save(learner_id):
    """The check to show whoever just saved a placement, or None.

    The placement is already saved, so a failure here must not fail the request;
    the list still reports the learner.
    """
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
    """Match the saved group again, for one created or corrected after the move."""
    if not settings.GROUP_CHECKS_ENABLED:
        return _switched_off()
    if request.method != "POST":
        return JsonResponse({"error": "Method not allowed."}, status=405)
    try:
        learner = EnrolmentUser.all_learners.filter(pk=pk).first()
        if learner is None:
            return JsonResponse({"error": "Learner not found."}, status=404)
        mirror_learner_placement(learner)
        return JsonResponse({"check": next(iter(find_checks(pk)), None)})
    except DatabaseError:
        return _unavailable()
