"""Free Course catalogue extras for the Module Builder card: learner counts and archive.

Free Courses live in their own tables (curriculum.free_courses), not in
curriculum.modules, so the module catalogue's learner badge and archive do not
reach them. These endpoints give the Free courses tab the same two facts:

* GET  curriculum/free-courses/authoring/summary/
       {"learnerCounts": {courseId: n}, "archivedCourseIds": [...], "archiveAvailable": bool}
* POST curriculum/free-courses/<course_id>/archive/   -> hides the course
* POST curriculum/free-courses/<course_id>/restore/   -> brings it back
* GET  curriculum/free-courses/<course_id>/learners/  -> the learners popup:
       each assigned learner (same row shape as the module dialog) with
       completed activities out of the course's current components.

Learner counts come from the canonical assignment table
Learner.learner_free_courses (one row per learner per course). Archive state is
curriculum.free_courses.status: 'active' is listed, 'inactive' is archived.
Until that column exists, reads report no archived courses and archive/restore
answer 503 with a sentence saying so. Nothing here deletes a course or any
learner record.
"""
from __future__ import annotations

import logging

from django.db import DatabaseError, connection, connections, transaction
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods

from learner_api.constants import ACCESS_CURRICULUM, ACCESS_FREE_COURSE_AUTHORING
from login.permissions import require_access, require_all_access


logger = logging.getLogger(__name__)

# Same alias the assignment writer uses (learner_api.free_course_assignments).
ASSIGNMENT_DB = "enrolment"
ARCHIVE_MISSING = (
    "Archiving free courses needs the status column on curriculum.free_courses, "
    "which this database does not have yet. Nothing was changed."
)


def _no_store(response):
    response["Cache-Control"] = "private, no-store"
    return response


def _error(code, message, status):
    return _no_store(JsonResponse({"error": {"code": code, "message": message}}, status=status))


def archive_available(cursor=None):
    if cursor is None:
        with connection.cursor() as own:
            return archive_available(own)
    cursor.execute(
        "SELECT EXISTS (SELECT 1 FROM information_schema.columns "
        "WHERE table_schema='curriculum' AND table_name='free_courses' AND column_name='status')"
    )
    return bool(cursor.fetchone()[0])


def learner_counts():
    """Assigned learners per Free Course: {course_id: count}."""
    with connections[ASSIGNMENT_DB].cursor() as cursor:
        cursor.execute(
            'SELECT free_course_ref, count(DISTINCT learner_id) '
            'FROM "Learner"."learner_free_courses" GROUP BY free_course_ref'
        )
        return {str(course_id): int(count) for course_id, count in cursor.fetchall()}


def archived_course_ids():
    with connection.cursor() as cursor:
        if not archive_available(cursor):
            return None
        cursor.execute("SELECT id FROM curriculum.free_courses WHERE status = 'inactive' ORDER BY updated_at DESC, id")
        return [str(row[0]) for row in cursor.fetchall()]


@require_access(ACCESS_CURRICULUM)
@require_http_methods(["GET"])
def summary(request):
    try:
        archived = archived_course_ids()
        return _no_store(JsonResponse({
            "learnerCounts": learner_counts(),
            "archivedCourseIds": archived or [],
            "archiveAvailable": archived is not None,
        }))
    except DatabaseError:
        logger.exception("Free course catalogue summary failed")
        return _error("free_course_summary_unavailable", "Learner counts for free courses could not be read. Reload to try again.", 503)


def _set_archived(request, course_id, archived):
    try:
        with connection.cursor() as cursor:
            if not archive_available(cursor):
                return _error("free_course_archive_unavailable", ARCHIVE_MISSING, 503)
            cursor.execute("SELECT course_name FROM curriculum.free_courses WHERE id=%s", [course_id])
            row = cursor.fetchone()
            if not row:
                return _error("not_found", "This free course no longer exists. Reload the catalogue.", 404)
            cursor.execute(
                "UPDATE curriculum.free_courses SET status=%s, updated_at=now() WHERE id=%s",
                ["inactive" if archived else "active", course_id],
            )
        return _no_store(JsonResponse({"courseId": course_id, "courseName": row[0], "archived": archived}))
    except DatabaseError:
        logger.exception("Free course archive change failed for %s", course_id)
        return _error("free_course_archive_failed", "The archive change could not be saved. Nothing was changed; try again.", 503)


@csrf_protect
@require_all_access(ACCESS_CURRICULUM, ACCESS_FREE_COURSE_AUTHORING)
@require_http_methods(["POST"])
def archive(request, course_id):
    return _set_archived(request, course_id, True)


@csrf_protect
@require_all_access(ACCESS_CURRICULUM, ACCESS_FREE_COURSE_AUTHORING)
@require_http_methods(["POST"])
def restore(request, course_id):
    return _set_archived(request, course_id, False)


# Completion counts only the course's current components, so a component that
# was removed from the course no longer inflates a learner's total.
_LEARNER_PROGRESS_SQL = '''
WITH current_components AS (
  SELECT c.id FROM curriculum.free_programme_components c
  JOIN curriculum.free_course_weeks w ON w.id = c.free_module_id
  WHERE w.course_id = %(course)s AND c.deleted_at IS NULL AND w.deleted_at IS NULL
)
SELECT l.enrolment_id,
       count(DISTINCT p.component_ref) FILTER (WHERE p.is_completed) AS completed,
       (SELECT count(*) FROM current_components) AS total
FROM "Learner".learner_free_courses a
JOIN "Learner".learners l ON l.id = a.learner_id
LEFT JOIN "Learner".learner_free_course_progress p
  ON p.learner_id = a.learner_id AND p.free_course_ref = a.free_course_ref
 AND p.deleted_at IS NULL AND p.status = 'active'
 AND p.component_ref IN (SELECT id FROM current_components)
WHERE a.free_course_ref = %(course)s AND l.enrolment_id IS NOT NULL
GROUP BY l.enrolment_id
'''


@require_access(ACCESS_CURRICULUM)
@require_http_methods(["GET"])
def learners(request, course_id):
    # Same row builder as the module learners dialog, so both popups read alike.
    from curriculum_api import learner_assignments
    from curriculum_api.directory.infrastructure.registration_reads import assigned_sources
    try:
        with connections[ASSIGNMENT_DB].cursor() as cursor:
            cursor.execute("SELECT course_name FROM curriculum.free_courses WHERE id=%s", [course_id])
            course = cursor.fetchone()
            if not course:
                return _error("not_found", "This free course no longer exists. Reload the catalogue.", 404)
            cursor.execute(_LEARNER_PROGRESS_SQL, {"course": course_id})
            progress = {str(enrolment_id): (int(completed), int(total)) for enrolment_id, completed, total in cursor.fetchall()}
            # The course's own component count, so a course with no learners
            # yet still says how many activities it has.
            cursor.execute(
                "SELECT count(*) FROM curriculum.free_programme_components c "
                "JOIN curriculum.free_course_weeks w ON w.id = c.free_module_id "
                "WHERE w.course_id = %s AND c.deleted_at IS NULL AND w.deleted_at IS NULL",
                [course_id],
            )
            total = int(cursor.fetchone()[0])
        sources = assigned_sources(list(progress), EnrolmentUser=learner_assignments.EnrolmentUser,
                                   with_placements=learner_assignments.with_placements)
        rows = []
        for source in sources:
            row = learner_assignments._row(source, True, 0)
            row["completedActivities"] = progress.get(str(source.pk), (0, total))[0]
            rows.append(row)
        return _no_store(JsonResponse({
            "courseId": course_id,
            "courseName": course[0],
            "totalActivities": total,
            "learners": rows,
        }))
    except DatabaseError:
        logger.exception("Free course learners read failed for %s", course_id)
        return _error("free_course_learners_unavailable", "The learners for this free course could not be read. Reload to try again.", 503)



# --- Assign / remove learners (the popup's "Assign more learners" and "Remove") ---
# Writes go through learner_api.free_course_assignments' own locked helpers, so the
# row shape and the learner read-cache bump stay exactly what the Enrolment
# assigner does. Only the assignment row changes: progress, completions and
# history in Learner.learner_free_course_progress are never touched.

LEARNER_FIELDS = ('id', 'username', 'email', 'programme_id', 'cohort_id', 'group_id',
                  'employer', 'organization', 'programme_status', 'learner_type')


def _change_one(enrolment_id, course_id, *, add):
    from learner_api import free_course_assignments as assignments
    from learner_api.models import EnrolmentUser, LearnerProfile
    from learner_api.response_cache import bump_learner
    from learner_api.mappers import _s

    try:
        source = EnrolmentUser.all_learners.using(ASSIGNMENT_DB).only("id", "learner_type").get(pk=enrolment_id)
    except (EnrolmentUser.DoesNotExist, ValueError):
        return "not_found"
    learner_type = _s(source.learner_type).lower()
    with transaction.atomic(using=ASSIGNMENT_DB):
        try:
            profile = assignments._locked_profile(source.pk, learner_type)
        except LearnerProfile.DoesNotExist:
            return "no_profile"
        current = assignments._locked_assignment_ids(profile.pk)
        if add:
            if course_id in current:
                return "unchanged"
            wanted = [*current, course_id]
        else:
            if course_id not in current:
                return "unchanged"
            wanted = [ref for ref in current if ref != course_id]
        names = assignments._canonical_course_names(wanted)
        assignments._replace_assignment_rows(profile.pk, wanted, names)
    bump_learner(learner_type, source.pk)
    return "changed"


@csrf_protect
@require_all_access(ACCESS_CURRICULUM, ACCESS_FREE_COURSE_AUTHORING)
@require_http_methods(["POST"])
def change_learners(request, course_id):
    import json
    try:
        payload = json.loads(request.body or b"{}")
    except (TypeError, ValueError, UnicodeDecodeError):
        return _error("validation_error", "Request body must be valid JSON.", 400)
    if not isinstance(payload, dict):
        return _error("validation_error", "Request body must be a JSON object.", 400)
    add = [str(value) for value in (payload.get("add") or []) if str(value).strip()]
    remove = [str(value) for value in (payload.get("remove") or []) if str(value).strip()]
    if not add and not remove:
        return _error("validation_error", "Choose at least one learner to add or remove.", 400)
    if len(add) + len(remove) > 500:
        return _error("validation_error", "Change at most 500 learners at a time.", 400)
    try:
        with connections[ASSIGNMENT_DB].cursor() as cursor:
            cursor.execute("SELECT course_name, status FROM curriculum.free_courses WHERE id=%s", [course_id])
            course = cursor.fetchone()
        if not course:
            return _error("not_found", "This free course no longer exists. Reload the catalogue.", 404)
        if add and course[1] == "inactive":
            return _error("course_archived", "This free course is archived. Restore it before assigning learners.", 409)
        results = {}
        for enrolment_id in add:
            results[enrolment_id] = _change_one(enrolment_id, course_id, add=True)
        for enrolment_id in remove:
            results[enrolment_id] = _change_one(enrolment_id, course_id, add=False)
    except DatabaseError:
        logger.exception("Free course learner change failed for %s", course_id)
        return _error("free_course_learners_failed", "The learner change could not be saved. Reload to see what was applied, then try again.", 503)
    counts = {key: sum(1 for value in results.values() if value == key) for key in ("changed", "unchanged", "not_found", "no_profile")}
    return _no_store(JsonResponse({"courseId": course_id, "results": results, "counts": counts}))


@require_access(ACCESS_CURRICULUM)
@require_http_methods(["GET"])
def learner_candidates(request, course_id):
    """Learners to pick from in Assign more learners, searched by name or email."""
    from django.db.models import Q
    from curriculum_api import learner_assignments
    term = (request.GET.get("q") or "").strip()
    if len(term) < 2:
        return _no_store(JsonResponse({"learners": []}))
    try:
        with connections[ASSIGNMENT_DB].cursor() as cursor:
            cursor.execute(
                'SELECT l.enrolment_id FROM "Learner".learner_free_courses a '
                'JOIN "Learner".learners l ON l.id = a.learner_id WHERE a.free_course_ref = %s',
                [course_id],
            )
            assigned = {str(row[0]) for row in cursor.fetchall() if row[0] is not None}
        sources = learner_assignments.with_placements(
            learner_assignments.EnrolmentUser.all_learners
            .filter(Q(username__icontains=term) | Q(email__icontains=term))
            .only(*LEARNER_FIELDS).order_by('username', 'id')[:50])
        rows = [learner_assignments._row(source, str(source.pk) in assigned, 0) for source in sources]
        return _no_store(JsonResponse({"learners": rows}))
    except DatabaseError:
        logger.exception("Free course learner search failed for %s", course_id)
        return _error("free_course_candidates_unavailable", "Learners could not be searched. Try again.", 503)


def _learner_directory(course_id, course_name):
    """Every learner, flagged when assigned: what the modules' Assign learners drawer reads."""
    from curriculum_api import learner_assignments
    with connections[ASSIGNMENT_DB].cursor() as cursor:
        cursor.execute(
            'SELECT l.enrolment_id FROM "Learner".learner_free_courses a '
            'JOIN "Learner".learners l ON l.id = a.learner_id WHERE a.free_course_ref = %s',
            [course_id],
        )
        assigned = {str(row[0]) for row in cursor.fetchall() if row[0] is not None}
    sources = learner_assignments.with_placements(
        learner_assignments.EnrolmentUser.all_learners.only(*LEARNER_FIELDS).order_by('username', 'id'))
    rows = [learner_assignments._row(source, str(source.pk) in assigned, 1) for source in sources]
    return {
        "target": {"scope": "free_course", "id": course_id, "name": course_name, "moduleCount": 1, "programmeName": ""},
        "learners": rows,
        "totals": {"learnerCount": len(rows), "assignedCount": sum(1 for row in rows if row["assigned"])},
    }


@csrf_protect
@require_http_methods(["GET", "POST", "DELETE"])
def learner_assignments_view(request, course_id):
    """The modules' Assign learners drawer, for a free course.

    GET lists every learner with an assigned flag; POST assigns and DELETE
    removes {"learnerIds": [...]}, learner by learner through _change_one, and
    answers in the drawer's result shape (failedIds are the ones to retry).
    """
    if request.method == "GET":
        return _assignments_read(request, course_id)
    return _assignments_write(request, course_id)


def _course_row(course_id):
    with connections[ASSIGNMENT_DB].cursor() as cursor:
        cursor.execute("SELECT course_name, status FROM curriculum.free_courses WHERE id=%s", [course_id])
        return cursor.fetchone()


@require_access(ACCESS_CURRICULUM)
def _assignments_read(request, course_id):
    try:
        course = _course_row(course_id)
        if not course:
            return JsonResponse({"error": "This free course no longer exists. Reload the catalogue."}, status=404)
        return _no_store(JsonResponse(_learner_directory(course_id, course[0])))
    except DatabaseError:
        logger.exception("Free course learner directory failed for %s", course_id)
        return JsonResponse({"error": "Learners could not be loaded. Try again."}, status=503)


@require_all_access(ACCESS_CURRICULUM, ACCESS_FREE_COURSE_AUTHORING)
def _assignments_write(request, course_id):
    import json
    try:
        course = _course_row(course_id)
        if not course:
            return JsonResponse({"error": "This free course no longer exists. Reload the catalogue."}, status=404)
        try:
            payload = json.loads(request.body or b"{}")
        except (TypeError, ValueError, UnicodeDecodeError):
            return JsonResponse({"error": "Request body must be valid JSON."}, status=400)
        values = payload.get("learnerIds") if isinstance(payload, dict) else None
        if not isinstance(values, list) or not values or len(values) > 500 or not all(str(value).isdecimal() for value in values):
            return JsonResponse({"error": "Select between 1 and 500 valid learners."}, status=400)
        add = request.method == "POST"
        if add and course[1] == "inactive":
            return JsonResponse({"error": "This free course is archived. Restore it before assigning learners."}, status=409)
        changed, failed, message = 0, [], ""
        for enrolment_id in dict.fromkeys(str(value) for value in values):
            try:
                outcome = _change_one(enrolment_id, course_id, add=add)
            except DatabaseError:
                logger.exception("Free course learner change failed for %s / %s", course_id, enrolment_id)
                outcome = "error"
            if outcome == "changed":
                changed += 1
            elif outcome == "no_profile":
                failed.append(enrolment_id)
                message = message or "Some learners have no learner record yet, so the course cannot be assigned to them."
            elif outcome in ("not_found", "error"):
                failed.append(enrolment_id)
                message = message or "Some learners could not be saved. Try again."
        if failed and len(failed) == len(values):
            return JsonResponse({"error": message or "The learner change could not be saved. Try again."}, status=503)
        return _no_store(JsonResponse({
            "assignedCount": len(values) - len(failed), "changedCount": changed, "moduleCount": 1,
            "failedIds": failed, "failureMessage": message,
        }))
    except DatabaseError:
        logger.exception("Free course learner assignments failed for %s", course_id)
        return JsonResponse({"error": "The learner change could not be saved. Reload to see what was applied, then try again."}, status=503)


@require_access(ACCESS_CURRICULUM)
@require_http_methods(["GET"])
def learner_progress(request, course_id, enrolment_id):
    """One learner's free-course progress, in the Learner Module Progress page's shape.

    View progress on a free course opens the same page as a module (as on main,
    where free courses were modules). This returns the fields that page reads
    from the module ksb-impact payload, built from the free-course tables:

    * learnerActivityPlan: one read-only row per current component, its status
      from Learner.learner_free_course_progress and its hours from the
      accepted Activity Log (learner_api.free_course_hours, the learner's own
      reader), so OTH matches what the learner sees.
    * otjhAchievement: planned = the components' expected OTJH.
    * learnerKsbConsumption is empty: free courses carry no KSB target.
    Nothing is written; canChangeStatus is false on every row.
    """
    from curriculum_api import learner_assignments
    from learner_api.free_course_hours import accepted_activity_seconds
    try:
        with connections[ASSIGNMENT_DB].cursor() as cursor:
            cursor.execute("SELECT course_name FROM curriculum.free_courses WHERE id=%s", [course_id])
            course = cursor.fetchone()
            if not course:
                return _error("not_found", "This free course no longer exists.", 404)
            cursor.execute(
                'SELECT l.id, a.id IS NOT NULL FROM "Learner".learners l '
                'LEFT JOIN "Learner".learner_free_courses a ON a.learner_id = l.id AND a.free_course_ref = %s '
                'WHERE l.enrolment_id = %s ORDER BY (a.id IS NOT NULL) DESC LIMIT 1',
                [course_id, enrolment_id],
            )
            learner = cursor.fetchone()
            if not learner:
                return _error("not_found", "This learner has no learner record.", 404)
            profile_id, assigned = learner
            cursor.execute(
                "SELECT w.id, w.week_number, w.title, c.id, c.type, c.title, c.expected_otjh, c.points, c.display_order "
                "FROM curriculum.free_course_weeks w "
                "JOIN curriculum.free_programme_components c ON c.free_module_id = w.id AND c.deleted_at IS NULL "
                "WHERE w.course_id = %s AND w.deleted_at IS NULL "
                "ORDER BY w.display_order, w.week_number, c.display_order, c.id",
                [course_id],
            )
            structure = cursor.fetchall()
            cursor.execute(
                "SELECT id FROM curriculum.free_course_weeks WHERE course_id = %s AND deleted_at IS NULL "
                "ORDER BY display_order, week_number, id",
                [course_id],
            )
            week_order = [row[0] for row in cursor.fetchall()]
            cursor.execute(
                'SELECT component_ref, activity_state, is_completed, completed_at '
                'FROM "Learner".learner_free_course_progress '
                "WHERE learner_id = %s AND free_course_ref = %s AND deleted_at IS NULL AND status = 'active'",
                [profile_id, course_id],
            )
            progress = {row[0]: row for row in cursor.fetchall()}
        seconds = accepted_activity_seconds(profile_id, [course_id]) if assigned else {}
        source = next(iter(learner_assignments.with_placements(
            learner_assignments.EnrolmentUser.all_learners.filter(pk=enrolment_id).only(*LEARNER_FIELDS))), None)
        row = learner_assignments._row(source, bool(assigned), 0) if source else {"name": "", "email": "", "cohort": "", "group": "", "programme": ""}
        identity = {**row, "id": str(profile_id), "enrolmentId": str(enrolment_id)}

        plan, planned_hours, achieved_hours = [], 0.0, 0.0
        for week_id, number, week_title, component_id, kind, title, otjh, points, order in structure:
            record = progress.get(component_id)
            state = "completed" if record and record[2] else ("in_progress" if record and record[1] not in (None, "", "not_started") else "not_started")
            hours = seconds.get((course_id, component_id))
            accepted = hours / 3600 if hours is not None else 0.0
            completed_at = record[3].isoformat() if record and record[3] else ""
            planned_hours += float(otjh or 0)
            achieved_hours += accepted
            plan.append({
                "activityPlanId": f"{course_id}:{component_id}",
                "learnerId": str(profile_id),
                "learnerName": identity.get("name", ""), "email": identity.get("email", ""),
                "cohort": identity.get("cohort", ""), "group": identity.get("group", ""),
                "componentId": component_id, "componentTitle": title, "componentType": kind,
                "moduleCatalogueId": course_id, "module": course[0],
                "weekId": week_id, "week": f"Week {int(number or 0):02d} – {week_title or 'Untitled week'}",
                "displayOrder": int(order or 0),
                "expectedOtjh": float(otjh or 0), "points": int(points or 0),
                "calculatedStatus": state, "displayStatus": state, "statusSource": "free_course_progress",
                "progressId": None, "progressIds": [], "progressStatus": state,
                "submittedAt": completed_at, "countsTowardAchievement": None,
                "source": "free_course_component", "canChangeStatus": False,
                "logState": {
                    "revision": 0, "snapshotHash": "", "displayStatus": state, "calculatedStatus": state,
                    "statusSource": "free_course_progress",
                    "actualOtjh": accepted if hours is not None else None, "acceptedOtjh": accepted,
                    "unallocatedAcceptedRecords": 0, "hoursSource": "Accepted Activity Log",
                    "startedAt": None, "endedAt": completed_at or None, "progressId": None, "accepted": None,
                },
            })
        return _no_store(JsonResponse({
            "scope": "free_course", "identifier": course_id, "view": "free_course_progress",
            "assigned": bool(assigned),
            "lineage": {"moduleTitle": course[0], "moduleCatalogueId": course_id, "programmeName": ""},
            "assignedLearners": [identity],
            "learnerActivityPlan": plan,
            "learnerActivities": [],
            "learnerKsbConsumption": [],
            "otjhAchievement": {"learners": [{"learnerId": str(profile_id), "plannedOtjh": round(planned_hours, 4), "achievedOtjh": round(achieved_hours, 4)}]},
            "weekOrder": week_order,
        }))
    except (DatabaseError, ValueError):
        logger.exception("Free course learner progress failed for %s / %s", course_id, enrolment_id)
        return _error("free_course_progress_unavailable", "This learner's progress could not be read. Reload to try again.", 503)
