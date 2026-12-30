"""Owned canonical Free Course catalogue, activity state and quiz completion.

Assignments and progress belong to Learner.learners, independently of normal
programme progress, hours and KSBs. The learner/session URL is resolved to that
canonical identity server-side; legacy memberships and enrolment JSON never
provide Free Course entitlement. Staff preview remains read-only.
"""

import json
import logging
from decimal import Decimal, InvalidOperation

from django.db import DatabaseError, connections
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from login.permissions import learner_self_only, learner_self_or_staff
from login import permissions
from login.errors import safe_sqlstate
from old_otjh.service import ServiceError

from curriculum_api.catalogue.infrastructure import free_course_rows as free_course_catalogue
from curriculum_api.catalogue.domain.content_values import active_component_rows
from curriculum_api.catalogue.domain.archive_policy import active_week_rows, programme_deleted_row
from curriculum_api.catalogue.infrastructure.database_reads import authoring_table_name
from curriculum_api.catalogue.domain.values import clean_str, truthy
from curriculum_api.catalogue.application.free_course_projection import free_programme_component_response

from .learner_detail import (
    _component_files,
    _component_resource_url,
    _video_url_from_settings,
    component_audio_url,
)
from .free_course_selectors import VALID_LEARNER_KINDS, assigned_course_ids, canonical_learner
from .mappers import _s
from .models import FREE_PROGRESS_ACTIVE, LearnerFreeCourseProgress, LearnerProfile
from .free_course_progress import ACTIVITY_STATES, save_activity_state, save_completion
from .free_course_ksbs import achievements_by_course, empty_achievement
from .free_course_hours import accepted_activity_seconds
from . import free_course_attempts, free_course_history
from .quizzes import _fetch_quiz, _scrub_answer_key
from quiz_api.grading import _grade_question
from quiz_api.answer_keys import quiz_submission_error

logger = logging.getLogger(__name__)

INACTIVE_COURSE_STATUSES = {"inactive", "archived"}

COURSE_COLUMNS = [
    "id", "course_name", "description", "cover_image_url", "display_order",
    "week_count", "component_count", "status",
]
WEEK_COLUMNS = [
    "id", "course_id", "week_number", "title", "summary",
    "learning_outcomes", "status", "holiday_note_enabled", "holiday_note",
    "legacy_copied_from_week_id", "display_order",
]
COMPONENT_SUMMARY_COLUMNS = [
    "id", "free_module_id", "type", "display_order", "expected_otjh",
]
COMPONENT_DETAIL_COLUMNS = [
    *COMPONENT_SUMMARY_COLUMNS, "title", "description", "settings_json",
]


def _error(message, status):
    return JsonResponse({"error": message}, status=status)


def _active_course_rows(rows):
    """Current catalogue courses only, including legacy lifecycle columns."""
    return [
        row for row in rows
        if not programme_deleted_row(row)
        and _s(row.get("status")).lower() not in INACTIVE_COURSE_STATUSES
        and not truthy(row.get("is_archived"))
    ]


def _catalogue_batch(reads):
    """Several curriculum reads in one round trip, with the same safe logging.

    ``reads`` is ``[(stage, table, where_sql, params, order_sql, columns), ...]``.
    """
    try:
        return free_course_catalogue.fetch_many([
            (table, where_sql, params, order_sql, columns)
            for _stage, table, where_sql, params, order_sql, columns in reads
        ])
    except DatabaseError as exc:
        logger.error(
            "free_course_catalogue_query_failed stage=%s table=%s type=%s sqlstate=%s",
            "+".join(read[0] for read in reads),
            "+".join(read[1] for read in reads),
            type(exc).__name__,
            safe_sqlstate(exc),
        )
        raise


def _completed_refs(learner_id, course_ids):
    """Canonical ``(course, component)`` completion keys for this learner.

    Only explicitly completed, active, non-deleted rows count; archives remain history.
    ``completed_at`` is not consulted, so an active row with an unknown date
    still counts.
    """
    return set(
        LearnerFreeCourseProgress.objects
        .filter(learner_id=learner_id, free_course_ref__in=course_ids,
                status=FREE_PROGRESS_ACTIVE, deleted_at__isnull=True, is_completed=True)
        .values_list("free_course_ref", "component_ref")
    )


WITHDRAWN_COMPLETION = (
    "This activity's completion was withdrawn, so it cannot be recorded again. "
    "Please contact your coach."
)


def _record_completion(learner_id, component_id, free_course_ref):
    """Use the same monotonic, archive-safe writer for quizzes and materials."""
    return save_completion(learner_id, component_id, free_course_ref, timezone.now())


def _activity_states(learner_id, course_ids):
    return {(course, component): state for course, component, state in
            LearnerFreeCourseProgress.objects.filter(
                learner_id=learner_id, free_course_ref__in=course_ids,
                status=FREE_PROGRESS_ACTIVE, deleted_at__isnull=True
            ).values_list('free_course_ref', 'component_ref', 'activity_state')}


def _activity(component):
    """Map one authored free-course component to the learner viewer shape.

    Reuses the same settings resolvers the ordinary module tree uses
    (``_video_url_from_settings`` / ``component_audio_url`` /
    ``_component_resource_url``), so a reading, video, podcast or slide deck
    opens on the free-course page exactly as it does on a normal module — but
    with curriculum allocation for Required guidance, but no awarded OTJ/KSBs.
    """
    settings = component.get("settings")
    if not isinstance(settings, dict):
        settings = {}
    ctype = _s(component.get("type")) or "activity"
    file_name = _s(settings.get("fileName")) or _s(settings.get("uploadedFileName")) or None
    # A quiz is only "available" when the curriculum author has linked a real
    # quiz to it (settings.linkedQuizId). An empty link reads as not-available,
    # exactly as in the normal modules. `manualUnlock` is the author's per-quiz
    # toggle in the free-courses builder: true = always open (no gating), false
    # = automatic (locked until the section's materials are complete).
    is_quiz = "quiz" in ctype.lower()
    # Resolved once: `files` below reports the same document as its first entry,
    # so the two must be read from one resolution rather than two.
    resource_url = _component_resource_url(settings)
    return {
        "componentId": _s(component.get("id")),
        "title": _s(component.get("title")),
        "type": ctype,
        # Curriculum allocation defines Required; it does not award OTJ hours.
        "expectedOtjh": component.get("expectedOtjh"),
        "description": _s(component.get("description")) or None,
        "videoUrl": _video_url_from_settings(settings),
        "audioUrl": component_audio_url(settings, ctype),
        "resourceUrl": resource_url,
        "contentHtml": _s(settings.get("readingContent")) or None,
        "fileName": file_name,
        # Everything the author attached, in their order. Entry 0 is the same
        # file `resourceUrl` points at; the rest are the extra attachments a
        # free-course reading, deck or podcast can carry.
        "files": _component_files(settings, resource_url, file_name),
        "downloadAllowed": bool(settings.get("downloadAllowed")),
        "quizId": (_s(settings.get("linkedQuizId")) or None) if is_quiz else None,
        "manualUnlock": bool(settings.get("manualUnlock")) if is_quiz else False,
    }


def _resolve_source(kind, pk):
    """Resolve the URL enrolment id to its canonical learner identity."""
    if kind not in VALID_LEARNER_KINDS:
        return None, _error(f"Unknown kind: {kind!r}. Expected 'commercial' or 'apprenticeship'.", 404)
    try:
        return canonical_learner(kind, pk), None
    except LearnerProfile.DoesNotExist:
        return None, _error("Learner not found.", 404)
    except DatabaseError:
        return None, _error("Could not read the learner record.", 503)


def _is_withdrawn(source):
    return any(str(getattr(source, field, '') or '').strip().casefold() == 'withdrawn'
               for field in ('lifecycle_status', 'programme_status'))


def _withdrawn_access(request, source):
    if not _is_withdrawn(source):
        return None
    account = permissions.authenticate_request(request)
    if request.method == 'GET' and getattr(account, 'role', None) in {'staff', 'admin'}:
        return None
    return _error('Free Course access is unavailable while your learner status is withdrawn.', 403)


def _in_clause(column, values):
    return f"{column} in ({', '.join(['%s'] * len(values))})", list(values)


def _scoped_rows(assigned_ids, *, include_component_settings=True):
    """Fetch only the assigned courses' course/week/component rows.

    The list path deliberately omits component settings and media. Detail reads
    include those columns for one assigned course only.
    """
    assigned_ids = list(dict.fromkeys(clean_str(value) for value in assigned_ids if clean_str(value)))
    if not assigned_ids:
        return {}, [], []
    course_where, course_params = _in_clause("id", assigned_ids)
    week_where, week_params = _in_clause("course_id", assigned_ids)
    # Components of the assigned courses' weeks, selected by course so all
    # three reads go to the database together (one round trip). Rows of an
    # archived or orphaned week are dropped below with the week itself.
    component_where = (
        f"free_module_id in (select id from {authoring_table_name(free_course_catalogue.FREE_COURSE_WEEKS_TABLE)} "
        f"where {week_where})"
    )
    course_rows, week_rows, component_rows = _catalogue_batch([
        ("courses", free_course_catalogue.FREE_COURSES_TABLE, course_where, course_params,
         "display_order, course_name, id", COURSE_COLUMNS),
        ("weeks", free_course_catalogue.FREE_COURSE_WEEKS_TABLE, week_where, week_params,
         "display_order, week_number, id", WEEK_COLUMNS),
        ("components", free_course_catalogue.FREE_COMPONENTS_TABLE, component_where, week_params,
         "display_order, title, id",
         COMPONENT_DETAIL_COLUMNS if include_component_settings else COMPONENT_SUMMARY_COLUMNS),
    ])
    courses_by_id = {clean_str(row.get("id")): row for row in _active_course_rows(course_rows)
                     if clean_str(row.get("id")) in assigned_ids}
    week_rows = active_week_rows(week_rows)
    # A legacy/orphan week must not resurrect a missing or archived course.
    week_rows = [week for week in week_rows if clean_str(week.get("course_id")) in courses_by_id]
    week_ids = {clean_str(week.get("id")) for week in week_rows if clean_str(week.get("id"))}
    component_rows = [
        row for row in active_component_rows(component_rows)
        if clean_str(row.get("free_module_id")) in week_ids
    ]
    return courses_by_id, week_rows, component_rows


def _course_detail(course_id, course_row, week_rows, component_rows, completed_refs,
                   activity_states=None, accepted_seconds=None, activity_times=None,
                   ksb_achievement=None):
    """Build one on-demand course tree in canonical curriculum order."""
    activities_by_week = {}
    for row in component_rows:
        activity = _activity(free_programme_component_response(row))
        key = (course_id, activity["componentId"])
        activity["completed"] = key in completed_refs
        activity["is_completed"] = activity["completed"]
        activity["activity_state"] = 'completed' if activity["completed"] else (
            (activity_states or {}).get(key, 'not_started'))
        if key in (activity_times or {}):
            activity["lastActivityAt"] = activity_times[key]
        if key in (accepted_seconds or {}):
            activity["acceptedActualSeconds"] = accepted_seconds[key]
        activities_by_week.setdefault(clean_str(row.get("free_module_id")), []).append(activity)

    weeks = []
    for week in week_rows:
        if clean_str(week.get("course_id")) != course_id:
            continue
        week_id = clean_str(week.get("id"))
        identity = free_course_catalogue.week_api_identity(week)
        weeks.append({
            **identity,
            "weekNumber": week.get("week_number") if isinstance(week.get("week_number"), int) else 0,
            "weekTitle": clean_str(week.get("title")),
            "weekSummary": clean_str(week.get("summary")),
            "summary": clean_str(week.get("summary")),
            "status": clean_str(week.get("status")),
            "learningOutcomes": week.get("learning_outcomes") if isinstance(week.get("learning_outcomes"), list) else [],
            "holidayNoteEnabled": bool(week.get("holiday_note_enabled")),
            "holidayNote": clean_str(week.get("holiday_note")),
            "displayOrder": week.get("display_order") if isinstance(week.get("display_order"), int) else 0,
            "activities": activities_by_week.get(week_id, []),
        })

    return {
        "freeCourseId": course_id,
        "courseName": clean_str(course_row.get("course_name")),
        "description": clean_str(course_row.get("description")),
        "coverImageUrl": clean_str(course_row.get("cover_image_url")),
        "weeks": weeks,
        "ksbAchievement": ksb_achievement or empty_achievement(),
        **({"acceptedActualSeconds": sum(
            activity.get("acceptedActualSeconds", 0)
            for week in weeks for activity in week["activities"])} if accepted_seconds else {}),
    }


def course_activity_counts(week_rows, component_rows, completed_refs, historical):
    """Count the same native/history population for cards and progress summaries."""
    course_by_week = {
        clean_str(week.get("id")): clean_str(week.get("course_id"))
        for week in week_rows
    }
    reused = {row["existing_free_component_ref"] for row in historical if row["existing_free_component_ref"]}
    totals, completed = {}, {}
    for row in component_rows:
        component_id = clean_str(row.get("id"))
        course_id = course_by_week.get(clean_str(row.get("free_module_id")))
        if not component_id or not course_id or component_id in reused:
            continue
        totals[course_id] = totals.get(course_id, 0) + 1
        if (course_id, component_id) in completed_refs:
            completed[course_id] = completed.get(course_id, 0) + 1
    for row in historical:
        course_id = row["free_course_ref"]
        totals[course_id] = totals.get(course_id, 0) + 1
        completed[course_id] = completed.get(course_id, 0) + int(row["completed"])
    return totals, completed


def _course_hour_records(source):
    """Read the same owner-validated historical evidence as Home."""
    from . import canonical_learning
    owner = canonical_learning.require_profile(source.enrolment_id)
    if owner['id'] != source.pk:
        raise ServiceError('The consolidated learner identity needs review.', status=409)
    return canonical_learning.entries_for(owner, monthly_summary=True)


def _course_actual_totals(source, native, component_rows, week_rows):
    """Read Home's accepted time once, retaining each course's identity."""
    from .home_free_courses import combined_seconds_by_course
    records = _course_hour_records(source)
    course_by_week = {clean_str(week.get('id')): clean_str(week.get('course_id')) for week in week_rows}
    visible = {(course_by_week.get(clean_str(row.get('free_module_id'))), clean_str(row.get('id')))
               for row in component_rows}
    return combined_seconds_by_course(records, {key: value for key, value in native.items() if key in visible})


@require_GET
@learner_self_or_staff(kwarg="pk")
def free_courses(request, kind, pk):
    """Return lightweight cards for this learner's current assignments.

    Component settings, media and quiz metadata are loaded only when one course
    is opened through :func:`free_course_detail`. Canonical assignments are the
    sole entitlement source; normal Learning Plan modules are unrelated.
    """
    source, error = _resolve_source(kind, pk)
    if error is not None:
        return error
    access_error = _withdrawn_access(request, source)
    if access_error is not None:
        return access_error

    try:
        assigned_ids = assigned_course_ids(source)
    except DatabaseError:
        return _error("Could not read the learner's free course assignments.", 503)
    if not assigned_ids:
        response = JsonResponse({"freeCourses": []})
        response["Cache-Control"] = "private, no-store"
        return response

    try:
        courses_by_id, week_rows, component_rows = _scoped_rows(
            assigned_ids, include_component_settings=False,
        )
    except DatabaseError:
        return _error("Could not read the free course catalogue.", 503)

    # This learner's own free-course completions — a separate store that never
    # touches OTJH/KSB or the programme's overall progress. A database failure is
    # not equivalent to having no progress and must remain visible to the caller.
    try:
        completed_refs = _completed_refs(source.pk, assigned_ids)
        accepted_seconds = accepted_activity_seconds(source.pk, assigned_ids)
        saved_times = free_course_attempts.activity_times(source.pk, assigned_ids)
        ksb_achievements = achievements_by_course(source.pk, assigned_ids)
        historical = free_course_history.activities(source.pk, list(courses_by_id))
        accepted_totals = _course_actual_totals(source, accepted_seconds, component_rows, week_rows)
    except ServiceError as exc:
        return _error(str(exc), exc.status)
    except DatabaseError:
        return _error("Could not read the learner's free course progress.", 503)

    course_by_week = {
        clean_str(week.get("id")): clean_str(week.get("course_id"))
        for week in week_rows
    }
    course_times = {}
    for (course_id, _component), at in saved_times.items():
        course_times[course_id] = max(at, course_times.get(course_id, at))

    reused = {r["existing_free_component_ref"] for r in historical if r["existing_free_component_ref"]}
    activity_totals, completed_totals = course_activity_counts(
        week_rows, component_rows, completed_refs, historical,
    )
    planned_totals = {}
    for row in component_rows:
        component_id = clean_str(row.get("id"))
        course_id = course_by_week.get(clean_str(row.get("free_module_id")))
        if not component_id or not course_id or component_id in reused:
            continue
        try:
            planned = Decimal(str(row.get("expected_otjh")))
            if planned.is_finite() and planned >= 0:
                planned_totals[course_id] = planned_totals.get(course_id, Decimal("0")) + planned
        except (InvalidOperation, TypeError, ValueError):
            pass

    week_totals = {}
    for week in week_rows:
        course_id = clean_str(week.get("course_id"))
        if course_id:
            week_totals[course_id] = week_totals.get(course_id, 0) + 1

    # Preserve Learning Plan order, but do not expose a missing/withdrawn
    # catalogue course. Its assignment record remains intact for history.
    result = []
    for course_id in assigned_ids:
        course = courses_by_id.get(course_id)
        if course is None:
            continue
        activity_count = activity_totals.get(course_id, 0)
        completed_count = min(completed_totals.get(course_id, 0), activity_count)
        result.append({
            "freeCourseId": course_id,
            "courseName": clean_str(course.get("course_name")),
            "description": clean_str(course.get("description")),
            "coverImageUrl": clean_str(course.get("cover_image_url")),
            "weekCount": week_totals.get(course_id, 0),
            "activityCount": activity_count,
            "completedActivities": completed_count,
            "progressPercentage": round((completed_count / activity_count) * 100) if activity_count else 0,
            "plannedHours": float(planned_totals.get(course_id, Decimal("0")).quantize(Decimal("0.0001"))),
            "ksbAchievement": ksb_achievements.get(course_id, empty_achievement()),
            **({"lastActivityAt": course_times[course_id]} if course_id in course_times else {}),
            **({"acceptedActualSeconds": accepted_totals[course_id]} if course_id in accepted_totals else {}),
        })

    response = JsonResponse({"freeCourses": result})
    response["Cache-Control"] = "private, no-store"
    return response


@require_GET
@learner_self_or_staff(kwarg="pk")
def free_course_detail(request, kind, pk, course_id):
    """Return one assigned course's canonical weeks and component content."""
    source, error = _resolve_source(kind, pk)
    if error is not None:
        return error
    access_error = _withdrawn_access(request, source)
    if access_error is not None:
        return access_error

    try:
        assigned_ids = set(assigned_course_ids(source))
    except DatabaseError:
        return _error("Could not read the learner's free course assignments.", 503)
    course_id = _s(course_id)
    if not course_id or course_id not in assigned_ids:
        return _error("Course not found.", 404)

    try:
        courses_by_id, week_rows, component_rows = _scoped_rows([course_id])
    except DatabaseError:
        return _error("Could not read the free course catalogue.", 503)
    course = courses_by_id.get(course_id)
    if course is None:
        return _error("Course not found.", 404)

    try:
        completed_refs = _completed_refs(source.pk, [course_id])
        activity_states = _activity_states(source.pk, [course_id])
        accepted_seconds = accepted_activity_seconds(source.pk, [course_id])
        saved_times = free_course_attempts.activity_times(source.pk, [course_id])
        ksb_achievements = achievements_by_course(source.pk, [course_id])
        historical = free_course_history.activities(source.pk, [course_id])
    except DatabaseError:
        return _error("Could not read the learner's free course progress.", 503)

    response = JsonResponse({
        "freeCourse": free_course_history.merge_detail(_course_detail(
            course_id, course, week_rows, component_rows, completed_refs,
            activity_states, accepted_seconds, saved_times,
            ksb_achievements.get(course_id, empty_achievement()),
        ), historical),
    })
    response["Cache-Control"] = "private, no-store"
    return response


@csrf_exempt
@require_POST
# Staff/admin preview is read-only; only the learner can create completion.
@learner_self_only(kwarg="pk")
def complete_free_course_activity(request, kind, pk):
    """Record that the learner finished one free-course activity.

    Writes to the isolated LearnerFreeCourseProgress store only — never OTJH,
    KSBs or the programme's overall progress. The component must belong to one
    of THIS learner's assigned free courses, or it 404s (existence-hiding).
    """
    source, error = _resolve_source(kind, pk)
    if error is not None:
        return error
    access_error = _withdrawn_access(request, source)
    if access_error is not None:
        return access_error

    try:
        payload = json.loads(request.body or b"{}")
    except ValueError:
        return _error("Request body must be valid JSON.", 400)
    component_id = _s(payload.get("componentId")) if isinstance(payload, dict) else ""
    if not component_id:
        return _error("componentId is required.", 400)
    if free_course_history.is_historical(component_id):
        return _error("Historical activities are review-only.", 409)
    activity_state = payload.get('activityState', 'completed')
    if not isinstance(activity_state, str) or activity_state not in ACTIVITY_STATES:
        return _error("Invalid activityState.", 400)

    try:
        assigned_ids = assigned_course_ids(source)
    except DatabaseError:
        return _error("Could not read the learner's free course assignments.", 503)
    if not assigned_ids:
        return _error("Activity not found.", 404)

    # Resolve the component within the learner's assigned courses, so a stray id
    # cannot record a completion against unassigned content.
    try:
        courses, week_rows, component_rows = _scoped_rows(
            assigned_ids, include_component_settings=False,
        )
    except DatabaseError:
        return _error("Could not read the free course catalogue.", 503)

    course_by_week = {clean_str(week.get("id")): clean_str(week.get("course_id")) for week in week_rows}
    free_course_ref = None
    found = False
    for row in component_rows:
        if clean_str(row.get("id")) == component_id:
            # Quiz completion is owned exclusively by the graded submit path
            # below.  The generic activity endpoint must never turn possession
            # of a component id into an ungraded quiz completion.
            if "quiz" in clean_str(row.get("type")).lower():
                return _error(
                    "Quiz activities can only be completed by passing the quiz.",
                    409,
                )
            if activity_state == 'reading_viewed' and clean_str(row.get('type')).lower() != 'reading':
                return _error("Only reading activities can be marked viewed.", 400)
            free_course_ref = course_by_week.get(clean_str(row.get("free_module_id")))
            found = bool(free_course_ref and free_course_ref in courses)
            break
    if not found:
        return _error("Activity not found.", 404)

    try:
        with free_course_attempts.active_learner_write(source.pk) as cursor:
            free_course_attempts.require_active_component(
                cursor, source.pk, free_course_ref, component_id,
            )
            recorded = (_record_completion(source.pk, component_id, free_course_ref)
                        if activity_state == 'completed' else save_activity_state(
                            source.pk, component_id, free_course_ref, activity_state))
            completed = recorded and (activity_state == 'completed' or
                                     (free_course_ref, component_id) in _completed_refs(source.pk, [free_course_ref]))
    except LookupError:
        return _error('Free Course access is unavailable while your learner status is withdrawn.', 403)
    except DatabaseError:
        return _error("Could not save your progress. Please try again.", 503)
    if not recorded:
        return _error(WITHDRAWN_COMPLETION, 409)

    response = JsonResponse({"componentId": component_id, "completed": completed})
    response["Cache-Control"] = "private, no-store"
    return response


def _resolve_quiz_component(source, component_id):
    """Find one quiz component within the learner's assigned courses.

    Returns (quiz_id:int, free_course_ref, error_response). The component must be
    an assigned quiz with a linked quiz — otherwise a 404/400 is returned so a
    stray id can never reach an unassigned or unlinked quiz.
    """
    if free_course_history.is_historical(component_id):
        return None, None, _error("Historical activities are review-only.", 409)
    assigned_ids = assigned_course_ids(source)
    if not assigned_ids:
        return None, None, _error("Activity not found.", 404)

    courses, week_rows, component_rows = _scoped_rows(assigned_ids)
    course_by_week = {clean_str(week.get("id")): clean_str(week.get("course_id")) for week in week_rows}
    for row in component_rows:
        if clean_str(row.get("id")) != component_id:
            continue
        free_course_ref = course_by_week.get(clean_str(row.get("free_module_id")))
        # An assignment record is not sufficient by itself: the course must
        # still exist in the canonical catalogue and the component must still
        # belong to one of its active weeks.
        if not free_course_ref or free_course_ref not in courses:
            return None, None, _error("Activity not found.", 404)
        mapped = _activity(free_programme_component_response(row))
        if not mapped.get("quizId"):
            return None, None, _error("No quiz is linked to this activity.", 400)
        try:
            quiz_id = int(str(mapped["quizId"]).strip())
        except (TypeError, ValueError):
            return None, None, _error("No quiz is linked to this activity.", 400)
        if not _quiz_owner_is_valid(quiz_id, free_course_ref, clean_str(row.get("free_module_id"))):
            return None, None, _error("This quiz is not available for this Free Course activity.", 409)
        return quiz_id, free_course_ref, None
    return None, None, _error("Activity not found.", 404)


def _quiz_owner_is_valid(quiz_id, course_id, week_id):
    """Accept exact canonical ownership or an unchanged legacy normal owner."""
    with connections["enrolment"].cursor() as cursor:
        cursor.execute(
            "select q.free_course_week_id,q.week_id,q.status,"
            "count(l.id) filter (where l.free_course_id=%s and l.free_course_week_id=%s "
            "and l.module_catalogue_id is null and l.week_id is null),"
            "count(l.id) filter (where l.free_course_id is not null or l.free_course_week_id is not null) "
            "from curriculum.quizzes q left join curriculum.quiz_course_links l on l.quiz_id=q.id "
            "where q.id=%s group by q.id,q.free_course_week_id,q.week_id,q.status",
            [course_id, week_id, quiz_id],
        )
        row = cursor.fetchone()
    if not row:
        return False
    canonical_week, normal_week, status, exact_links, canonical_links = row
    if clean_str(status).lower() != "published":
        return False
    if not canonical_week and exact_links == 1 and canonical_links == 1:
        return True
    if canonical_week:
        return str(canonical_week) == week_id and not normal_week and exact_links == 1 and canonical_links == 1
    # The 110 legacy references remain read-only and usable only while they
    # still have an explicit normal Curriculum owner and no canonical link.
    return bool(normal_week) and canonical_links == 0


@require_GET
@learner_self_or_staff(kwarg="pk")
def free_course_quiz(request, kind, pk, component_id):
    """Return a quiz only through an eligible, currently assigned component."""
    source, error = _resolve_source(kind, pk)
    if error is not None:
        return error
    access_error = _withdrawn_access(request, source)
    if access_error is not None:
        return access_error

    if free_course_history.is_historical(component_id):
        try:
            result = free_course_history.review(source.pk, component_id, assigned_course_ids(source))
        except DatabaseError:
            return _error('Could not read historical quiz results.', 503)
        if result is None:
            return _error('Activity not found.', 404)
        response = JsonResponse(result)
        response['Cache-Control'] = 'private, no-store'
        return response

    # Staff history must survive an unpublished/unlinked current quiz. This
    # branch is reachable only by staff: withdrawn learners were denied above.
    if _is_withdrawn(source):
        try:
            assigned = assigned_course_ids(source)
            _, _, components = _scoped_rows(assigned)
            component = next((row for row in components if clean_str(row.get('id')) == component_id
                              and 'quiz' in clean_str(row.get('type')).lower()), None)
            if component is None:
                return _error('Activity not found.', 404)
            attempts = free_course_attempts.history(source.pk, component_id)
        except DatabaseError:
            return _error('Could not read historical quiz results.', 503)
        response = JsonResponse({'id': 0, 'title': clean_str(component.get('title')),
                                 'questions': [], 'passingGrade': 0, 'attempts': attempts,
                                 'historyOnly': True})
        response['Cache-Control'] = 'private, no-store'
        return response

    try:
        quiz_id, _free_course_ref, error = _resolve_quiz_component(source, component_id)
    except DatabaseError:
        return _error("Could not read the free course catalogue.", 503)
    if error is not None:
        return error

    try:
        quiz = _fetch_quiz(quiz_id)
    except DatabaseError:
        return _error("Could not read this quiz. Please try again.", 503)
    if quiz is None:
        return _error("Quiz not found.", 404)

    try:
        attempts = free_course_attempts.history(source.pk, component_id)
    except DatabaseError:
        return _error("Could not read your quiz history. Please try again.", 503)
    response = JsonResponse({**_scrub_answer_key(quiz), "attempts": attempts})
    response["Cache-Control"] = "private, no-store"
    return response


@csrf_exempt
@require_POST
@learner_self_only(kwarg="pk")
def submit_free_course_quiz(request, kind, pk, component_id):
    """Grade a free-course quiz and, on a pass, record its completion.

    Reuses the ordinary quiz reader/grader. Saves the canonical attempt and
    passing completion atomically; neither write awards hours or programme progress.
    """
    source, error = _resolve_source(kind, pk)
    if error is not None:
        return error
    access_error = _withdrawn_access(request, source)
    if access_error is not None:
        return access_error

    try:
        payload = json.loads(request.body or b"{}")
    except ValueError:
        return _error("Request body must be valid JSON.", 400)
    submitted = payload.get("answers") if isinstance(payload, dict) else None
    if not isinstance(submitted, dict):
        return _error("answers must be an object keyed by question id.", 400)

    try:
        quiz_id, free_course_ref, error = _resolve_quiz_component(source, component_id)
    except DatabaseError:
        return _error("Could not read the free course catalogue.", 503)
    if error is not None:
        return error

    try:
        quiz = _fetch_quiz(quiz_id)
    except DatabaseError:
        return _error("Could not read this quiz. Please try again.", 503)
    if quiz is None:
        return _error("Quiz not found.", 404)

    grading_error = quiz_submission_error(quiz, submitted)
    if grading_error:
        return _error(grading_error, 409)

    earned = 0.0
    possible = 0.0
    breakdown = []
    for question in quiz["questions"]:
        result = _grade_question(question, submitted.get(str(question["id"])))
        earned += result["earned"]
        possible += result["possible"]
        breakdown.append({
            "questionId": question["id"],
            "correct": result["correct"],
            "earned": result["earned"],
            "possible": result["possible"],
            "correctAnswer": result["correctAnswer"],
        })
    grade_pct = round((earned / possible) * 100, 1) if possible else 0.0
    passed = grade_pct >= (quiz["passingGrade"] or 0)

    result = {
        "componentId": component_id,
        "grade": grade_pct,
        "passed": passed,
        "passingGrade": quiz["passingGrade"] or 0,
        "breakdown": breakdown,
    }
    try:
        attempt_id = free_course_attempts.submission_id(
            payload.get('submissionId'), source.pk, component_id, quiz_id, submitted)
        result = free_course_attempts.save(
            source.pk, free_course_ref, component_id, attempt_id, quiz, submitted, result)
    except (ValueError, TypeError):
        return _error("Invalid or conflicting submission identity. Start a new attempt.", 409)
    except LookupError:
        return _error(WITHDRAWN_COMPLETION, 409)
    except DatabaseError:
        return _error("Your quiz could not be saved. Please retry the same submission.", 503)
    response = JsonResponse(result)
    response["Cache-Control"] = "private, no-store"
    return response
