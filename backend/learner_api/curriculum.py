"""Read-only curriculum lookups for the training-plan builder.

Data source: normalized tables in the `curriculum` schema.

Cascade (mirrors the builder UI):
    programmes                -> curriculum.programmes
    cohorts?programme=        -> curriculum.cohorts
    groups?programme=&cohort= -> curriculum.groups
    modules?programme=        -> authored modules for the programme (NOT filtered
                                 by cohort/group — modules belong to the programme)
    weeks?module=             -> weeks for a module
    components?week=          -> components for a week

How the authoring tables link together:
    programmes(program_id, name)
        the master grid — one row per module scheduled for a group.
    modules(module_catalogue_id, programme_id, title)
        authored module content linked by programme/module ids (and, by
        title, to that group's module_name).
    weeks(id, module_catalogue_id)      -> belongs to a module
    components(id, week_id)             -> belongs to a week
Modules, weeks and components follow the module_catalogue_id / week_id chain.
"""
import json

from django.db import DatabaseError, connections
from django.http import JsonResponse

from curriculum_api.programme_name_sql import programme_name_sql
from curriculum_api.archive_state import live_sql
from curriculum_api.week_visibility import visible_child_sql, visible_week_sql
from curriculum_api.catalogue.infrastructure.course_storage_reads import read_sql

from .ksb_sources import PROFILE, STANDARD, parse_source, resolve_source


def _conn():
    return connections["enrolment"]


def _rows(sql, params=None):
    with _conn().cursor() as cur:
        cur.execute(read_sql(sql, _conn()), params or [])
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]


def _error(message, status):
    return JsonResponse({"error": message}, status=status)


def _guard(fn):
    """Wrap a lookup so DB errors become a clean 502 instead of a 500."""
    try:
        return JsonResponse({"results": fn()})
    except DatabaseError as exc:
        return _error(f"Database error: {exc}", 502)


def programmes(request):
    if request.method != "GET":
        return _error("Method not allowed.", 405)
    if request.GET.get("format") == "options":
        return _guard(lambda: _rows(
            "SELECT programme_id AS id, name AS title FROM curriculum.programmes "
            "WHERE " + live_sql("programmes") + " ORDER BY name, programme_id", []))

    return _guard(lambda: [
        r["name"]
        for r in _rows(
            "SELECT DISTINCT COALESCE(NULLIF(name, ''), NULLIF(programme_id, '')) AS name "
            "FROM curriculum.programmes "
            "WHERE COALESCE(NULLIF(name, ''), NULLIF(programme_id, '')) IS NOT NULL "
            "  AND " + live_sql("programmes") + " "
            "ORDER BY name"
        )
    ])


def cohorts(request):
    if request.method != "GET":
        return _error("Method not allowed.", 405)
    if request.GET.get("format") == "options":
        programme_id = (request.GET.get("programme_id") or "").strip()
        if not programme_id:
            return _error("Choose the parent placement IDs.", 400)
        return _guard(lambda: _rows("SELECT cohort_id AS id, cohort_name AS title FROM curriculum.cohorts WHERE programme_id = %s ORDER BY cohort_name, cohort_id", [programme_id]))

    programme = (request.GET.get("programme") or "").strip()
    if not programme:
        return _error("programme query param is required.", 400)
    return _guard(lambda: [
        r["cohort_name"]
        for r in _rows(
            "SELECT DISTINCT cohort_name FROM curriculum.cohorts "
            "WHERE cohort_name IS NOT NULL AND cohort_name <> '' "
            "  AND (" + programme_name_sql('cohorts') + " = %s OR programme_id = %s) "
            "ORDER BY cohort_name",
            [programme, programme],
        )
    ])


def groups(request):
    if request.method != "GET":
        return _error("Method not allowed.", 405)
    if request.GET.get("format") == "options":
        programme_id = (request.GET.get("programme_id") or "").strip()
        cohort_id = (request.GET.get("cohort_id") or "").strip()
        if not programme_id or not cohort_id:
            return _error("Choose the parent placement IDs.", 400)
        return _guard(lambda: _rows("SELECT group_id AS id, group_name AS title FROM curriculum.groups WHERE programme_id = %s AND cohort_id = %s ORDER BY group_name, group_id", [programme_id, cohort_id]))

    programme = (request.GET.get("programme") or "").strip()
    cohort = (request.GET.get("cohort") or "").strip()
    if not programme or not cohort:
        return _error("programme and cohort query params are required.", 400)
    return _guard(lambda: [
        r["group_name"]
        for r in _rows(
            "SELECT DISTINCT group_name FROM curriculum.groups "
            "WHERE group_name IS NOT NULL AND group_name <> '' "
            "  AND (" + programme_name_sql('"groups"') + " = %s OR programme_id = %s) "
            # curriculum.groups no longer stores cohort_name; a named cohort is
            # matched through curriculum.cohorts by the group's cohort_id.
            "  AND (cohort_id IN (SELECT cohort_id FROM curriculum.cohorts WHERE cohort_name = %s) "
            "       OR cohort_id = %s) "
            "ORDER BY group_name",
            [programme, programme, cohort, cohort],
        )
    ])


def modules(request):
    if request.method != "GET":
        return _error("Method not allowed.", 405)
    programme = (request.GET.get("programme") or "").strip()
    if not programme:
        return _error("programme query param is required.", 400)
    # Modules belong to the programme in the normalized curriculum schema.
    return _guard(lambda: [
        {"id": r["module_catalogue_id"], "title": r["title"] or r["module_catalogue_id"]}
        for r in _rows(
            "SELECT module_catalogue_id, title FROM curriculum.modules "
            "WHERE programme_id = %s OR " + programme_name_sql('modules') + " = %s "
            "   OR %s LIKE " + programme_name_sql('modules') + " || ' %%' "
            "ORDER BY title",
            [programme, programme, programme],
        )
    ])


def weeks(request):
    if request.method != "GET":
        return _error("Method not allowed.", 405)
    module = (request.GET.get("module") or "").strip()
    if not module:
        return _error("module query param is required.", 400)
    return _guard(lambda: [
        {"id": r["id"], "title": r["title"] or f"Week {r['week_number']}", "weekNumber": r["week_number"]}
        for r in _rows(
            "SELECT id, week_number, title FROM curriculum.weeks "
            "WHERE module_catalogue_id = %s "
            f"AND {visible_week_sql('weeks')} "
            "ORDER BY week_number, display_order",
            [module],
        )
    ])


def components(request):
    if request.method != "GET":
        return _error("Method not allowed.", 405)
    week = (request.GET.get("week") or "").strip()
    if not week:
        return _error("week query param is required.", 400)
    return _guard(lambda: [
        {
            "id": r["id"],
            "title": r["title"] or r["type"],
            "type": r["type"],
            "expectedOtjh": float(r["expected_otjh"]) if r["expected_otjh"] is not None else None,
        }
        for r in _rows(
            "SELECT id, type, title, expected_otjh FROM curriculum.components "
            "WHERE week_id = %s "
            f"AND {visible_child_sql('components')} "
            "ORDER BY display_order",
            [week],
        )
    ])


def _source_row(raw_source):
    """The KSB list an applied source names, shaped like a ksb_profiles row.

    A standard ('standard:st0596-v1-0') is read from curriculum.ksb_standard_definitions.
    A profile id is read even once archived: the programme still applies it,
    and Skills Radar answers were given against its items.
    """
    kind, source_id = parse_source(raw_source)
    if kind == PROFILE:
        return None  # Retired definition source; historical answers remain in their owner.
    if kind == STANDARD:
        resolved = resolve_source(raw_source, using="enrolment")
        if not resolved.items:
            return None
        return {
            "id": resolved.source_value,
            "name": resolved.label,
            "ksb_items": [
                {"id": item["id"], "type": item["type"], "code": item["code"],
                 "title": item["title"], "description": item["description"]}
                for item in resolved.items
            ],
        }
    return None


def _ksb_profile_row(programme):
    """Resolve one exact programme identity to its canonical standard/version."""
    from curriculum_api.canonical_read_sql import standard_source_sql
    programme = (programme or '').strip()
    if not programme:
        return None
    rows = _rows(f"SELECT p.programme_id, {standard_source_sql('p')} AS ksb_profile_source_id "
                 "FROM curriculum.programmes p WHERE programme_id=%s OR name=%s "
                 "ORDER BY (programme_id=%s) DESC LIMIT 2", [programme, programme, programme])
    if not rows or (len(rows)>1 and rows[0]['programme_id'] != programme):
        return None
    return _source_row(rows[0].get('ksb_profile_source_id') or '')


_KSB_KIND = {"K": "Knowledge", "S": "Skill", "B": "Behaviour"}


def ksb_profile_for_programme(programme):
    """(standard, results) for a programme's authored KSB profile.

    Shared by the ksb_profile view and the enrolment review form, which shows the
    learner's Skills Radar answers against these same KSBs. Returns (None, []) for
    an unmapped programme so callers can say "none authored yet" rather than fail.
    """
    return _profile_results(_ksb_profile_row(programme), programme)


def ksb_profile_for_source(source_value, label=""):
    """(standard, results) for one explicit source, e.g. the profile or standard
    a learner's Skills Radar was answered against -- archived or not -- so a
    signed assessment keeps its titles after the programme changes source."""
    return _profile_results(_source_row(source_value) if source_value else None, label)


def _profile_results(row, programme):
    if row is None:
        return None, []

    items = row.get("ksb_items")
    if isinstance(items, str):
        try:
            items = json.loads(items)
        except ValueError:
            items = []
    if not isinstance(items, list):
        items = []

    results = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        type_ = (item.get("type") or "").strip().upper()
        number = str(item.get("code") or item.get("number") or "").strip()
        # 'K' + '1' -> 'K1'. Authored codes are sometimes already prefixed.
        code = number if number[:1].upper() in _KSB_KIND else f"{type_}{number}"
        title = (item.get("title") or item.get("description") or "").strip()
        results.append({
            "id": str(item.get("id") or f"{row['id']}-{index}"),
            "theme": (item.get("theme") or _KSB_KIND.get(type_, "")).strip(),
            "kind": _KSB_KIND.get(type_, "Knowledge"),
            "codes": [code] if code else [],
            "title": title,
            "displayOrder": item.get("displayOrder", index),
        })

    results.sort(key=lambda r: (r["displayOrder"] if isinstance(r["displayOrder"], int) else 0))
    for r in results:
        r.pop("displayOrder", None)

    return {"id": row["id"], "label": row.get("name") or programme}, results


def ksb_profile(request):
    """The KSB list a learner should self-assess against, for their programme.

        GET /learner_api/curriculum/ksb-profile/?programme=<name>

    Returns {standard: {id, label}, results: [Ksb]} shaped for the Skills Radar
    step. An unmapped programme returns an empty list rather than an error, so
    the step can say "none authored yet" instead of failing.
    """
    if request.method != "GET":
        return _error("Method not allowed.", 405)
    programme = (request.GET.get("programme") or "").strip()
    if not programme:
        return _error("programme query param is required.", 400)

    try:
        standard, results = ksb_profile_for_programme(programme)
    except DatabaseError as exc:
        return _error(f"Database error: {exc}", 502)

    return JsonResponse({"standard": standard, "results": results})
