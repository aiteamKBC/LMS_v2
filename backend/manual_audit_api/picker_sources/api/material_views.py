"""LMS material pickers: enrolled courses, course materials, material content, the catalogue and group activities."""
from django.db import DatabaseError, connections
from django.http import HttpRequest, JsonResponse
from django.views.decorators.http import require_GET
from manual_audit_api.common import CONN, duration_min_sql, normalize_lms_category
from manual_audit_api.picker_sources.domain.picker_values import _CATALOG_TYPES
from manual_audit_api.picker_sources.infrastructure.plan_members import _plan_learner
from manual_audit_api.plan_tables import ensure_plan_tables


@require_GET
def picker_lms_courses(request: HttpRequest) -> JsonResponse:
    """The learner's enrolled LMS courses (mirror groups), like the portal's
    Enrolled Courses page — name + how many materials it holds for them."""
    try:
        group_id = int(request.GET.get("group_id", ""))
    except ValueError:
        return JsonResponse({"error": "group_id is required"}, status=400)
    try:
        with connections[CONN].cursor() as cur:
            ensure_plan_tables(cur)
            learner = _plan_learner(cur, group_id)
            if not learner:
                return JsonResponse({"error": "This plan has no learner."}, status=404)
            _aptem_id, learner_id = learner
            # Counts cover the WHOLE course content (any learner's sync), not
            # just what this learner has result rows for.
            cur.execute(
                '''
                select g.group_id, g.group_name, count(distinct r.activity_id) as materials
                from "Manual_audit".group_learners gl
                join "Manual_audit".groups g on g.group_id = gl.group_id
                left join "Manual_audit".activity_results r
                  on r.group_id = gl.group_id
                where gl.learner_id = %s
                group by g.group_id, g.group_name
                order by materials desc, g.group_name
                ''',
                [learner_id],
            )
            rows = cur.fetchall()
    except (KeyError, DatabaseError) as error:
        return JsonResponse({"error": "Could not load the courses.", "details": str(error)}, status=503)
    return JsonResponse({
        "items": [
            {"course_id": row[0], "name": row[1], "materials": row[2]}
            for row in rows
        ],
    })


@require_GET
def picker_lms_course_materials(request: HttpRequest) -> JsonResponse:
    """One course's materials for the plan's learner — every lecture the
    course holds (attempted or not), with THEIR status on each, dated so the
    client can lay them out week by week like the course page."""
    try:
        group_id = int(request.GET.get("group_id", ""))
        course_id = int(request.GET.get("course_id", ""))
    except ValueError:
        return JsonResponse({"error": "group_id and course_id are required"}, status=400)
    try:
        with connections[CONN].cursor() as cur:
            ensure_plan_tables(cur)
            learner = _plan_learner(cur, group_id)
            if not learner:
                return JsonResponse({"error": "This plan has no learner."}, status=404)
            _aptem_id, learner_id = learner
            # The COURSE's full content (every material any enrolled learner
            # was ever synced with), LEFT-joined with THIS learner's own
            # result — an untouched material still shows, marked not done.
            cur.execute(
                f'''
                select a.activity_id, a.title, a.activity_type, a.activity_date,
                       {duration_min_sql('a')} as configured_duration_min,
                       (a.video_iframe_url is not null and a.video_iframe_url <> '') as has_iframe,
                       (a.reading_iframe_url is not null and a.reading_iframe_url <> ''
                        or a.reading_text_body is not null and a.reading_text_body <> '') as has_text,
                       (a.quiz_id is not null) as has_quiz,
                       r.status, r.reading_viewed, r.quiz_attempted, r.quiz_passed,
                       r.video_completed, r.quiz_score, r.quiz_maximum_score
                from (
                    select distinct activity_id
                    from "Manual_audit".activity_results
                    where group_id = %s
                ) course
                join "Manual_audit".activities a on a.activity_id = course.activity_id
                left join "Manual_audit".activity_results r
                  on r.activity_id = course.activity_id
                 and r.group_id = %s and r.learner_id = %s
                order by a.activity_date nulls last, lower(a.title)
                ''',
                [course_id, course_id, learner_id],
            )
            rows = cur.fetchall()
    except (KeyError, DatabaseError) as error:
        return JsonResponse({"error": "Could not load the course materials.", "details": str(error)}, status=503)

    items = []
    for (activity_id, title, activity_type, activity_date, duration_min,
         has_iframe, has_text, has_quiz, status, reading_viewed,
         quiz_attempted, quiz_passed, video_completed, quiz_score,
         quiz_maximum_score) in rows:
        category = normalize_lms_category(activity_type, title)
        if category not in {"video", "audio", "reading+quiz"}:
            continue
        items.append({
            "material_ref": f"lms:{activity_id}",
            "activity_id": activity_id,
            "title": title,
            "category": category,
            "date": activity_date.isoformat() if activity_date else None,
            "suggested_hours": round(float(duration_min) / 60.0, 2) if duration_min else None,
            "has_iframe": bool(has_iframe),
            "has_text": bool(has_text),
            "has_quiz": bool(has_quiz),
            "status": status,
            "reading_viewed": reading_viewed,
            "quiz_attempted": quiz_attempted,
            "quiz_passed": quiz_passed,
            "video_completed": video_completed,
            "quiz_score": float(quiz_score) if quiz_score is not None else None,
            "quiz_maximum_score": float(quiz_maximum_score) if quiz_maximum_score is not None else None,
        })
    return JsonResponse({"items": items, "course_id": course_id})


@require_GET
def picker_material_content(request: HttpRequest) -> JsonResponse:
    """One material's embeddable content + the plan learner's state on it —
    the bundle expansion renders each grouped reading/quiz through this."""
    try:
        group_id = int(request.GET.get("group_id", ""))
        activity_id = int(request.GET.get("activity_id", ""))
    except ValueError:
        return JsonResponse({"error": "group_id and activity_id are required"}, status=400)
    try:
        with connections[CONN].cursor() as cur:
            ensure_plan_tables(cur)
            learner = _plan_learner(cur, group_id)
            if not learner:
                return JsonResponse({"error": "This plan has no learner."}, status=404)
            _aptem_id, learner_id = learner
            cur.execute(
                '''
                select a.title, a.video_iframe_url, a.reading_iframe_url,
                       a.reading_type, (a.quiz_id is not null) as has_quiz,
                       r.status, r.reading_viewed, r.quiz_attempted,
                       r.quiz_passed, r.quiz_score
                from "Manual_audit".activities a
                left join "Manual_audit".activity_results r
                  on r.activity_id = a.activity_id and r.learner_id = %s
                where a.activity_id = %s
                order by r.quiz_passed desc nulls last
                limit 1
                ''',
                [learner_id, activity_id],
            )
            row = cur.fetchone()
    except (KeyError, DatabaseError) as error:
        return JsonResponse({"error": "Could not load the material.", "details": str(error)}, status=503)
    if not row:
        return JsonResponse({"error": "Material not found."}, status=404)
    (title, video_url, reading_url, reading_type, has_quiz, status,
     reading_viewed, quiz_attempted, quiz_passed, quiz_score) = row

    from manual_audit_api.plan_projection import activity_content_url

    return JsonResponse({
        "activity_id": activity_id,
        "title": title,
        "iframe_url": activity_content_url(video_url, reading_url, reading_type),
        "has_quiz": bool(has_quiz),
        "status": status,
        "reading_viewed": reading_viewed,
        "quiz_attempted": quiz_attempted,
        "quiz_passed": quiz_passed,
        "quiz_score": float(quiz_score) if quiz_score is not None else None,
    })


@require_GET
def picker_materials(request: HttpRequest) -> JsonResponse:
    """LMS materials, ranked by the group's own engagement.

    ?group_id=&type=video|reading+quiz|audio&search=&scope=group|all&limit=&offset=
    scope=group (default): only materials the members' LMS accounts touched,
    ranked by engaged-member count. scope=all: the full 10k catalogue.
    """
    try:
        group_id = int(request.GET.get("group_id", ""))
    except ValueError:
        return JsonResponse({"error": "group_id is required"}, status=400)
    type_param = str(request.GET.get("type") or "").strip().lower()
    if type_param and type_param not in _CATALOG_TYPES:
        return JsonResponse({"error": "type must be video, reading+quiz, or audio"}, status=400)
    catalog_type = _CATALOG_TYPES.get(type_param, "")
    search = str(request.GET.get("search") or "").strip()[:200]
    scope = str(request.GET.get("scope") or "group").strip()
    try:
        limit = min(max(int(request.GET.get("limit", "50")), 1), 200)
        offset = max(int(request.GET.get("offset", "0")), 0)
    except ValueError:
        return JsonResponse({"error": "limit/offset must be integers"}, status=400)

    columns = f'''
        a.activity_id, a.activity_type, a.title, a.activity_date,
        {duration_min_sql('a')} as configured_duration_min,
        (coalesce(a.video_iframe_url, '') <> '' or coalesce(a.reading_iframe_url, '') <> '') as has_iframe,
        coalesce(a.reading_text_body, '') <> '' as has_text,
        a.quiz_id is not null as has_quiz
    '''
    filters = "(%s = '' or a.activity_type = %s) and (%s = '' or a.title ilike '%%' || %s || '%%')"
    filter_params = [catalog_type, catalog_type, search, search]

    try:
        with connections[CONN].cursor() as cur:
            ensure_plan_tables(cur)
            if scope == "all":
                cur.execute(
                    f'''
                    select {columns}, 0 as engaged_members
                    from "Manual_audit".activities a
                    where {filters}
                    order by a.title, a.activity_id
                    limit %s offset %s
                    ''',
                    [*filter_params, limit, offset],
                )
            else:
                cur.execute(
                    f'''
                    with member_lms as (
                        select l.learner_id
                        from "Manual_audit".learners l
                        join "Manual_audit".plan_group_members pm
                          on pm.aptem_id = l.aptem_id and pm.left_at is null and pm.group_id = %s
                        where l.learner_id is not null
                    )
                    select {columns}, count(distinct r.learner_id) as engaged_members
                    from "Manual_audit".activities a
                    join "Manual_audit".activity_results r on r.activity_id = a.activity_id
                    join member_lms m on m.learner_id = r.learner_id
                    where {filters}
                    group by a.activity_id, a.activity_type, a.title, a.activity_date,
                             a.configured_duration_min, a.video_iframe_url,
                             a.reading_iframe_url, a.reading_text_body, a.quiz_id
                    order by engaged_members desc, a.title, a.activity_id
                    limit %s offset %s
                    ''',
                    [group_id, *filter_params, limit, offset],
                )
            rows = cur.fetchall()
    except (KeyError, DatabaseError) as error:
        return JsonResponse({"error": "Could not load materials.", "details": str(error)}, status=503)

    items = []
    for row in rows:
        duration_min = float(row[4]) if row[4] is not None else None
        items.append({
            "material_ref": f"lms:{row[0]}",
            "activity_id": row[0],
            "type": row[1],
            "title": row[2],
            "activity_date": row[3].isoformat() if row[3] else None,
            "suggested_hours": round(duration_min / 60, 2) if duration_min else None,
            "has_iframe": bool(row[5]),
            "has_text": bool(row[6]),
            "has_quiz": bool(row[7]),
            "engaged_members": row[8],
        })
    return JsonResponse({"items": items, "scope": scope, "limit": limit, "offset": offset})


@require_GET
def picker_group_activities(request: HttpRequest) -> JsonResponse:
    """One LMS group's curriculum titles (?group_id=&type=), overrides applied.

    group_activities x activities with coalesce(override.title, title) —
    group_activity_overrides holds per-group edits where NULL/blank means
    "inherit the shared value". These tables exist only in "Last_audit"
    (never mirrored), so this reads the source schema directly, like
    picker_assignments does for learner_assignments.
    """
    try:
        group_id = int(request.GET.get("group_id", ""))
    except ValueError:
        return JsonResponse({"error": "group_id is required"}, status=400)
    type_param = str(request.GET.get("type") or "").strip().lower()
    if type_param and type_param not in _CATALOG_TYPES:
        return JsonResponse({"error": "type must be video, reading+quiz, or audio"}, status=400)
    catalog_type = _CATALOG_TYPES.get(type_param, "")

    try:
        with connections[CONN].cursor() as cur:
            cur.execute(
                '''
                select a.activity_id,
                       coalesce(nullif(btrim(o.title), ''), a.title) as title,
                       a.activity_type,
                       a.activity_date,
                       ga.position
                from "Last_audit".group_activities ga
                join "Last_audit".activities a on a.activity_id = ga.activity_id
                left join "Last_audit".group_activity_overrides o
                  on o.group_id = ga.group_id and o.activity_id = ga.activity_id
                where ga.group_id = %s
                  and (%s = '' or lower(a.activity_type) = lower(%s))
                order by ga.position nulls last, title, a.activity_id
                ''',
                [group_id, catalog_type, catalog_type],
            )
            rows = cur.fetchall()
    except (KeyError, DatabaseError) as error:
        return JsonResponse({"error": "Could not load the group's activities.", "details": str(error)}, status=503)
    return JsonResponse({
        "items": [
            {
                "activity_id": row[0],
                "title": row[1],
                "activity_type": row[2],
                "activity_date": row[3].isoformat() if row[3] else None,
                "position": row[4],
            }
            for row in rows
        ]
    })
