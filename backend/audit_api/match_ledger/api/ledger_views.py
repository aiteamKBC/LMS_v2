"""Read endpoints of the auditor-copy ledger: health, summaries, profile, activities, sessions and quiz attempts.

Moved from audit_api/learner_match_ledger_views.py unchanged.
"""
import datetime
import json

from audit_api.db_source import resolve
from audit_api.learner_exclusions import is_excluded_learner
from audit_api.match_ledger.domain.session_matching import (
    _clean_title,
    _norm_group,
    _parse_attendance_key,
    _recording_course,
    _significant_tokens,
    _title_session_date,
)
from audit_api.match_ledger.domain.value_parsing import _period_label, _training_plan_from_audit
from audit_api.match_ledger.infrastructure.ledger_source import (
    CONN,
    PROGRAMME_NAME,
    _fetch_profile_row,
    _learner_id,
    _load_rows,
)
from audit_api.match_ledger.infrastructure.profile_sources import (
    _load_profile_learner,
    _load_profile_sources,
)
from django.db import DatabaseError, connections
from django.http import HttpRequest, JsonResponse
from django.views.decorators.http import require_GET


def _integer_param(request, name, default, minimum, maximum):
    raw = request.GET.get(name)
    if raw is None or raw == "":
        return default
    value = int(raw)
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return value


@require_GET
def health(_request: HttpRequest) -> JsonResponse:
    alias = resolve(CONN)
    with connections[alias].cursor() as cursor:
        cursor.execute("SELECT current_database(), now()")
        database, timestamp = cursor.fetchone()
    return JsonResponse({"ok": True, "database": database, "time": timestamp})


@require_GET
def learner_summaries(request: HttpRequest) -> JsonResponse:
    """Per-learner totals + the filter option lists (learners/periods/
    categories/months) the copy UI needs. Matches ``getLearners()``."""
    try:
        period = request.GET.get("period", "").strip()
        search = request.GET.get("search", "").strip().lower()[:100]
        position = request.GET.get("position", "").strip().lower()
        if period and (len(period) != 7 or period[4] != "-" or not period.replace("-", "").isdigit()):
            raise ValueError("period must use YYYY-MM format")
        if position not in ("", "behind", "ahead"):
            raise ValueError("position must be behind or ahead")
    except (TypeError, ValueError) as error:
        return JsonResponse({"error": "Invalid query parameters", "details": str(error)}, status=400)

    try:
        learners_raw = _load_rows()
    except (KeyError, DatabaseError) as error:
        return JsonResponse(
            {"error": "Could not read Audit.learner_match from the enrolment database.", "details": str(error)},
            status=503,
        )

    # Only surface months up to the current one, and only those where real
    # activity happened — so the dropdown never defaults to empty future
    # scaffolding (the structure is planned out to 2028).
    current_period = datetime.date.today().strftime("%Y-%m")
    period_values = set()
    categories = set()
    month_labels = {}
    for learner in learners_raw:
        for activity in learner["activities"]:
            if activity["activity_category"]:
                categories.add(activity["activity_category"])
            bucket = activity["activity_period"]
            if bucket and activity["activity_date"] and bucket <= current_period:
                period_values.add(bucket)
                month_labels[bucket] = activity["month_unit"] or bucket

    summaries = []
    for learner in learners_raw:
        month_hours = learner["month_hours"]
        if period:
            entry_hours = month_hours.get(period, {"planned": 0.0, "completed": 0.0})
            planned = entry_hours["planned"]
            actual = entry_hours["completed"]
            activities = [item for item in learner["activities"] if item["activity_period"] == period]
        else:
            # Cumulative programme totals (all planned months + all completed).
            planned = sum(value["planned"] for value in month_hours.values())
            actual = sum(value["completed"] for value in month_hours.values())
            activities = learner["activities"]
        dates = [
            item["activity_date"] for item in activities
            if item["activity_date"] and item["activity_date"][:7] <= current_period
        ]
        otjh_summary = learner.get("otjh_summary") or {}
        otjh_months = learner.get("otjh_months") or {}
        month_adjustment = otjh_months.get(period) if period else None
        summaries.append({
            "id": _learner_id(learner["name"]),
            "name": learner["name"],
            "entries": len(activities),
            "planned_hours": round(planned, 2),
            "actual_hours": round(actual, 2),
            "gap_hours": round(actual - planned, 2),
            "last_activity_date": max(dates) if dates else None,
            "program_status": learner.get("program_status") or "Unknown",
            "has_break_in_learning": bool(learner.get("has_break_in_learning")),
            "coach": learner.get("coach") or {"name": None, "email": None},
            # Off-the-job-hours adjustment: the whole-programme summary plus, when
            # a period is selected, that month's specific breakdown + flag.
            "otjh": {
                "adjusted": bool(otjh_summary.get("adjusted")),
                "applied_date": otjh_summary.get("applied_date"),
                "note": otjh_summary.get("note"),
                "flagged_count": otjh_summary.get("flagged_count") or 0,
                "status_counts": otjh_summary.get("status_counts") or {},
                "band_target_h": otjh_summary.get("band_target_h"),
                "band_correct_h": otjh_summary.get("band_correct_h"),
                "flagged_months": otjh_summary.get("flagged_months") or [],
                "month": month_adjustment if isinstance(month_adjustment, dict) else None,
                "month_flagged": bool(month_adjustment.get("flagged")) if isinstance(month_adjustment, dict) else False,
            },
        })

    if search:
        summaries = [item for item in summaries if search in item["name"].lower()]
    if position == "behind":
        summaries = [item for item in summaries if item["gap_hours"] < 0]
    elif position == "ahead":
        summaries = [item for item in summaries if item["gap_hours"] >= 0]

    ordered_periods = sorted(period_values)
    return JsonResponse({
        "learners": summaries,
        "months": [
            {"number": index + 1, "label": month_labels[value]}
            for index, value in enumerate(ordered_periods)
        ],
        "categories": sorted(categories),
        "periods": [
            {"value": value, "label": _period_label(value)}
            for value in ordered_periods
        ],
    })


@require_GET
def learner_profile(request: HttpRequest) -> JsonResponse:
    """Return the rich cross-source profile for any Last_audit learner."""
    learner_key = request.GET.get("learner", "").strip().lower()
    if not learner_key or len(learner_key) > 200:
        return JsonResponse({"error": "A valid learner is required."}, status=400)
    if is_excluded_learner(learner_key, learner_key):
        return JsonResponse({"error": "Learner not found."}, status=404)

    try:
        learner = _load_profile_learner(learner_key)
    except (KeyError, DatabaseError) as error:
        return JsonResponse(
            {"error": "Could not read the learner from Last_audit.", "details": str(error)},
            status=503,
        )

    if learner is None:
        try:
            learner = _fetch_profile_row(learner_key)
        except DatabaseError as error:
            return JsonResponse(
                {"error": "Could not read the learner profile.", "details": str(error)},
                status=503,
            )
    if learner is None:
        return JsonResponse({"error": "Learner not found."}, status=404)

    try:
        sources = _load_profile_sources(
            learner["aptem_id"],
            learner.get("email"),
            learner.get("name"),
        )
    except DatabaseError as error:
        return JsonResponse(
            {"error": "Could not load the learner profile sources.", "details": str(error)},
            status=503,
        )

    training_plan = _training_plan_from_audit(learner.get("training_plan"))

    return JsonResponse({
        "id": _learner_id(learner["name"]),
        "aptem_id": str(learner["aptem_id"]),
        "name": learner["name"],
        "email": learner.get("email"),
        "programme": learner.get("programme_name") or PROGRAMME_NAME,
        "programme_status": (
            sources["programme_status"]
            if sources["programme_status"] not in (None, "", "Unknown")
            else learner.get("programme_status") or "Unknown"
        ),
        "break_in_learning": sources["break_in_learning"],
        "coach": learner.get("coach") or {"name": None, "email": None},
        "planned_hours": sources["learning_delivery"].get("planned_hours"),
        "learning_delivery": sources["learning_delivery"],
        "contracts": sources["contracts"],
        "training_plan": training_plan,
        "skills_radar": sources["skills_radar"],
        "certifications": sources["certifications"],
        "employment": sources["employment"],
        "programme_understanding": sources["programme_understanding"],
    })


@require_GET
def learner_activities(request: HttpRequest) -> JsonResponse:
    """Paginated, filtered activity rows. Matches ``getLearnerActivities()``."""
    try:
        limit = _integer_param(request, "limit", 25, 1, 200)
        offset = _integer_param(request, "offset", 0, 0, 1_000_000)
        search = request.GET.get("search", "").strip().lower()[:100]
        learner_filter = request.GET.get("learner", "").strip().lower()
        learner_search = request.GET.get("learner_search", "").strip().lower()[:100]
        category = request.GET.get("category", "").strip().lower()
        period = request.GET.get("period", "").strip()
        if period and (len(period) != 7 or period[4] != "-" or not period.replace("-", "").isdigit()):
            raise ValueError("period must use YYYY-MM format")
    except (TypeError, ValueError) as error:
        return JsonResponse({"error": "Invalid query parameters", "details": str(error)}, status=400)

    try:
        learners_raw = _load_rows()
    except (KeyError, DatabaseError) as error:
        return JsonResponse(
            {"error": "Could not read Audit.learner_match from the enrolment database.", "details": str(error)},
            status=503,
        )

    in_scope = []
    for learner in learners_raw:
        learner_id = _learner_id(learner["name"])
        if learner_filter and learner_filter not in (learner_id, str(learner["aptem_id"])):
            continue
        if learner_search and learner_search not in learner["name"].lower():
            continue
        in_scope.append(learner)

    rows = [item for learner in in_scope for item in learner["activities"]]
    if period:
        rows = [item for item in rows if item["activity_period"] == period]
    if category:
        rows = [item for item in rows if (item["activity_category"] or "").lower() == category]
    if search:
        rows = [
            item for item in rows
            if search in (item["activity_unit"] or "").lower()
            or search in (item["plan_id"] or "").lower()
            or search in (item["activity_description"] or "").lower()
            or search in (item["learner"] or "").lower()
        ]

    rows.sort(key=lambda item: (item["activity_date"] is None, item["activity_date"] or "", item["learner"]))

    # Header totals use the curated month.hours (authoritative), not the noisy
    # per-activity tracked time — summed over the in-scope learners / period.
    planned_total = 0.0
    actual_total = 0.0
    for learner in in_scope:
        if period:
            entry = learner["month_hours"].get(period)
            if entry:
                planned_total += entry["planned"]
                actual_total += entry["completed"]
        else:
            planned_total += sum(value["planned"] for value in learner["month_hours"].values())
            actual_total += sum(value["completed"] for value in learner["month_hours"].values())
    planned_total = round(planned_total, 2)
    actual_total = round(actual_total, 2)
    total = len(rows)
    # For the single-learner + single-month view (the monthly report/journal),
    # surface that month's OTJH adjustment (hour breakdown + flag).
    otjh_month = None
    if period and len(in_scope) == 1:
        candidate = in_scope[0].get("otjh_months", {}).get(period)
        if isinstance(candidate, dict):
            # Attach the programme-level applied timestamp so the monthly report
            # can show when the OTJH adjustment was run.
            summary = in_scope[0].get("otjh_summary") or {}
            otjh_month = {**candidate, "applied_date": summary.get("applied_date"), "note": summary.get("note")}
    return JsonResponse({
        "items": rows[offset : offset + limit],
        "total": total,
        "planned_total": planned_total,
        "actual_total": actual_total,
        "limit": limit,
        "offset": offset,
        "otjh": otjh_month,
    })


@require_GET
def activity_learners(request: HttpRequest) -> JsonResponse:
    """All learners who have a given activity (by component id), each with their
    own log entry on it. Powers the "Learner activity records" table on the
    activity-detail page — a per-activity, cross-learner view. Same response
    shape as ``learner_activities`` so the UI table can consume it unchanged."""
    component = request.GET.get("component", "").strip()
    search = request.GET.get("search", "").strip().lower()[:100]
    if not component:
        return JsonResponse({"items": [], "total": 0, "planned_total": 0.0, "actual_total": 0.0, "limit": 0, "offset": 0})

    try:
        learners_raw = _load_rows()
    except (KeyError, DatabaseError) as error:
        return JsonResponse(
            {"error": "Could not read Audit.learner_match from the enrolment database.", "details": str(error)},
            status=503,
        )

    rows = []
    for learner in learners_raw:
        if search and search not in learner["name"].lower():
            continue
        for item in learner["activities"]:
            if str(item["plan_id"]) == component:
                rows.append(item)

    rows.sort(key=lambda item: (item["actual_lms_hours"] is None, -(item["actual_lms_hours"] or 0), item["learner"]))
    planned_total = round(sum(item["planned_hours"] or 0 for item in rows), 2)
    actual_total = round(sum(item["actual_lms_hours"] or 0 for item in rows), 2)
    return JsonResponse({
        "items": rows,
        "total": len(rows),
        "planned_total": planned_total,
        "actual_total": actual_total,
        "limit": len(rows),
        "offset": 0,
    })


@require_GET
def attendance_session(request: HttpRequest) -> JsonResponse:
    """Everything about one live session, given any one learner's attendance key.

    Returns (a) every learner who attended the *same* session — matched by the
    key's date + normalised group, not the per-learner key — as activity rows
    the "Learner activity records" table can render, and (b) the session's
    recordings (LMS lessons whose title-date equals the session date and whose
    course name overlaps the group), for the content-preview panel."""
    key = request.GET.get("key", "").strip()
    parsed = _parse_attendance_key(key)
    if not parsed:
        return JsonResponse({"error": "key must look like <learner_id>_<YYYY-MM-DD>_<group>"}, status=400)
    _learner_part, date, group_raw = parsed
    norm_group = _norm_group(group_raw)

    try:
        learners_raw = _load_rows()
    except (KeyError, DatabaseError) as error:
        return JsonResponse(
            {"error": "Could not read Audit.learner_match from the enrolment database.", "details": str(error)},
            status=503,
        )

    # (a) attendees — same date + same normalised group, one row per learner.
    attendees = []
    for learner in learners_raw:
        for item in learner["activities"]:
            if item.get("session_date") == date and item.get("session_group") == norm_group:
                attendees.append(item)
    attendees.sort(key=lambda item: item["learner"])

    # (b) recordings — LMS lessons whose title is dated to this session day. On a
    # given day more than one course can run (e.g. a PPC session and a PMO
    # session), so rather than a fixed word-overlap threshold we assign each
    # dated recording to whichever of that day's sessions its course name best
    # matches, and keep the ones that land on THIS session. This copes with
    # topical titles that share only one word with the group ("… PMO …").
    sessions_on_date = {}  # normalised group -> significant-token set
    for learner in learners_raw:
        for item in learner["activities"]:
            group = item.get("session_group")
            if item.get("session_date") == date and group and group not in sessions_on_date:
                sessions_on_date[group] = _significant_tokens(group)

    recordings = {}
    for learner in learners_raw:
        for item in learner["activities"]:
            source_url = item.get("source_url")
            if not source_url:
                continue
            title = item.get("activity_unit")
            if _title_session_date(title) != date:
                continue
            course_tokens = _significant_tokens(_recording_course(title))
            scores = {group: len(course_tokens & tokens) for group, tokens in sessions_on_date.items()}
            best = max(scores.values(), default=0)
            # Keep only if this session is (one of) the best match and it is a
            # real match (>0 shared words), so unrelated same-day courses split.
            if best <= 0 or scores.get(norm_group, 0) != best:
                continue
            component = item.get("plan_id")
            if component in recordings:
                continue
            recordings[component] = {
                "component_id": component,
                "title": _clean_title(title),
                "preview_url": source_url,
                "week": item.get("week"),
            }
    recordings_list = sorted(recordings.values(), key=lambda rec: rec["title"])

    planned_total = round(sum(item["planned_hours"] or 0 for item in attendees), 2)
    actual_total = round(sum(item["actual_lms_hours"] or 0 for item in attendees), 2)
    return JsonResponse({
        "session": {
            "date": date,
            "group": group_raw,
            "group_label": norm_group,
            "module": attendees[0]["activity_unit"] if attendees else None,
        },
        "recordings": recordings_list,
        "items": attendees,
        "total": len(attendees),
        "planned_total": planned_total,
        "actual_total": actual_total,
        "limit": len(attendees),
        "offset": 0,
    })


@require_GET
def quiz_attempt(request: HttpRequest) -> JsonResponse:
    """Return one learner's graded quiz body for a quiz component, read from the
    Audit.learner_match.quiz_attempts jsonb column (keyed by component id,
    attempted quizzes only). Shape: {title, status, quiz_body: {questions: [...]}}.
    Uses the jsonb ``->`` operator to extract just the one quiz rather than
    hauling the whole (large) column back."""
    learner = request.GET.get("learner", "").strip().lower()
    component = request.GET.get("component", "").strip()
    if not learner or not component:
        return JsonResponse({"error": "learner and component are required"}, status=400)
    try:
        with connections[resolve(CONN)].cursor() as cur:
            cur.execute(
                '''
                select quiz_attempts -> %s
                from "Audit".learner_match
                where lower(learner_name) = %s
                  and programme_structure ->> 'programme' = %s
                limit 1
                ''',
                [component, learner, PROGRAMME_NAME],
            )
            row = cur.fetchone()
    except (KeyError, DatabaseError) as error:
        return JsonResponse({"error": "Could not read quiz attempts.", "details": str(error)}, status=503)

    attempt = row[0] if row else None
    if isinstance(attempt, str):
        try:
            attempt = json.loads(attempt)
        except ValueError:
            attempt = None
    return JsonResponse({"component_id": component, "attempt": attempt or None})
