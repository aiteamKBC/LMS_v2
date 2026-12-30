"""Assignment and KSB pickers: name-keyed Aptem assignments, their evidence, and IfATE KSB codes."""
from django.db import DatabaseError, connections
from django.http import HttpRequest, JsonResponse
from django.views.decorators.http import require_GET
from manual_audit_api.common import CONN
from manual_audit_api.picker_sources.infrastructure.plan_members import _member_ids
from manual_audit_api.plan_tables import assignment_name_key, ensure_plan_tables


@require_GET
def picker_assignments(request: HttpRequest) -> JsonResponse:
    """Aptem assignments for the group's members, aggregated by normalised name.

    Component ids are unique per learner, so aggregation and the plan ref use
    the name key; each row carries the per-learner (aptem_id -> component_id)
    resolution the plan POST snapshots into plan_assignment_refs.
    """
    try:
        group_id = int(request.GET.get("group_id", ""))
    except ValueError:
        return JsonResponse({"error": "group_id is required"}, status=400)

    try:
        with connections[CONN].cursor() as cur:
            ensure_plan_tables(cur)
            members = _member_ids(cur, group_id)
            if not members:
                return JsonResponse({"items": [], "member_count": 0})
            cur.execute(
                '''
                select aptem_id, component_id, component_name,
                       to_char(assignment_month::date, 'YYYY-MM') as month,
                       status, planned_hours, actual_hours
                from "Last_audit".learner_assignments
                where aptem_id = any(%s)
                order by component_name, aptem_id
                ''',
                [members],
            )
            rows = cur.fetchall()
    except (KeyError, DatabaseError) as error:
        return JsonResponse({"error": "Could not load assignments.", "details": str(error)}, status=503)

    aggregated = {}
    for aptem_id, component_id, component_name, month, status, planned, actual in rows:
        key = assignment_name_key(component_name)
        bucket = aggregated.setdefault(key, {
            "material_ref": f"asg:{key}",
            "name_key": key,
            "name": str(component_name or "").strip(),
            "learners": [],
            "status_counts": {},
            "month_counts": {},
            "suggested_hours": None,
        })
        bucket["learners"].append({
            "aptem_id": aptem_id,
            "component_id": component_id,
            "component_name": str(component_name or "").strip(),
            "assignment_month": month,
            "status": status,
        })
        status_key = str(status or "Unknown")
        bucket["status_counts"][status_key] = bucket["status_counts"].get(status_key, 0) + 1
        if month:
            bucket["month_counts"][month] = bucket["month_counts"].get(month, 0) + 1
        if bucket["suggested_hours"] is None and planned is not None:
            bucket["suggested_hours"] = float(planned)

    items = sorted(aggregated.values(), key=lambda item: item["name"].lower())
    for item in items:
        item["learner_count"] = len(item["learners"])
    return JsonResponse({"items": items, "member_count": len(members)})


@require_GET
def picker_ksbs(request: HttpRequest) -> JsonResponse:
    """The IfATE standard KSB codes, grouped K/S/B, optionally per standard."""
    standard = str(request.GET.get("standard") or "").strip()[:300]
    search = str(request.GET.get("search") or "").strip()[:200]
    reference = str(request.GET.get('standardRef') or '').strip()[:40]
    version = str(request.GET.get('standardVersion') or '').strip()[:40]
    if bool(reference) != bool(version):
        return JsonResponse({'error': 'Select both Standard reference and version.'}, status=400)
    try:
        with connections[CONN].cursor() as cur:
            cur.execute('select distinct standard_title from curriculum.ksb_standard_definitions order by 1')
            standards = [row[0] for row in cur.fetchall()]
            if standard and not reference:
                cur.execute('''select distinct standard_ref,standard_version from curriculum.ksb_standard_definitions
                    where standard_title=%s''', [standard])
                identities = cur.fetchall()
                if len(identities) > 1:
                    return JsonResponse({'error': 'Standard title is ambiguous; select its reference and version.'}, status=409)
            cur.execute(
                '''
                select ksb_code, ksb_type, ksb_description,id,standard_ref,standard_version
                from curriculum.ksb_standard_definitions
                where (%s = '' or standard_title = %s)
                  and (%s = '' or (upper(standard_ref)=upper(%s) and standard_version=%s))
                  and (%s = '' or ksb_description ilike '%%' || %s || '%%' or ksb_code ilike %s || '%%')
                order by ksb_type, length(ksb_code), ksb_code
                ''',
                [standard, standard, reference, reference, version, search, search, search],
            )
            rows = cur.fetchall()
    except (KeyError, DatabaseError) as error:
        return JsonResponse({"error": "Could not load the KSB list.", "details": str(error)}, status=503)

    grouped = {"K": [], "S": [], "B": []}
    type_map = {"knowledge": "K", "skill": "S", "behaviour": "B"}
    for code, ksb_type, description, definition_id, standard_ref, standard_version in rows:
        bucket = type_map.get(str(ksb_type or "").strip().lower())
        if not bucket:
            bucket = (str(code or "?")[:1].upper() if str(code or "?")[:1].upper() in grouped else None)
        if bucket:
            grouped[bucket].append({"code": code, "description": description,
                'standardKsbId': definition_id, 'standardRef': standard_ref, 'standardVersion': standard_version})
    return JsonResponse({"standards": standards, "ksbs": grouped, "standard": standard})


@require_GET
def picker_assignment_evidence(request: HttpRequest) -> JsonResponse:
    """Per-learner submitted documents for one plan assignment (name-keyed).

    Components resolve LIVE from ``Last_audit.learner_assignments`` by the
    normalised name (so the files show BEFORE the assignment is even added
    to the plan) -> fetching_evidence.evidence_items; preview/download reuses
    the existing /manual_audit_api/evidence/<id>/open streaming endpoint
    (inline PDF + Office viewer), so an assignment doc previews "like any
    document".
    """
    try:
        group_id = int(request.GET.get("group_id", ""))
    except ValueError:
        return JsonResponse({"error": "group_id is required"}, status=400)
    name_key = str(request.GET.get("name_key") or "").strip()
    if not name_key:
        return JsonResponse({"error": "name_key is required"}, status=400)

    from manual_audit_api.plan_projection import _SLUG_SQL

    slug = _SLUG_SQL.format(column="la.component_name")
    try:
        with connections[CONN].cursor() as cur:
            ensure_plan_tables(cur)
            cur.execute(
                f'''
                select pm.aptem_id, pm.learner_name,
                       ei.evidence_id, ei.evidence_name, ei.evidence_kind,
                       ei.evidence_status, ei.submission_date,
                       (ei.file_blob is not null and ei.file_blob <> '') as has_blob,
                       ei.source_file_url
                from "Manual_audit".plan_group_members pm
                join "Last_audit".learner_assignments la
                  on la.aptem_id = pm.aptem_id and {slug} = %s
                left join fetching_evidence.evidence_items ei
                  on ei.learner_id = la.aptem_id and ei.component_id = la.component_id
                where pm.group_id = %s and pm.left_at is null
                order by lower(coalesce(pm.learner_name, '')), pm.aptem_id,
                         ei.submission_date desc nulls last
                ''',
                [name_key, group_id],
            )
            rows = cur.fetchall()
    except (KeyError, DatabaseError) as error:
        return JsonResponse({"error": "Could not load assignment evidence.", "details": str(error)}, status=503)

    learners = {}
    seen_docs = set()
    for (aptem_id, learner_name, evidence_id, evidence_name, evidence_kind,
         evidence_status, submission_date, has_blob, source_file_url) in rows:
        bucket = learners.setdefault(aptem_id, {
            "aptem_id": aptem_id,
            "name": learner_name,
            "documents": [],
        })
        if evidence_id is None or (aptem_id, evidence_id) in seen_docs:
            continue
        seen_docs.add((aptem_id, evidence_id))
        bucket["documents"].append({
            "evidence_id": evidence_id,
            "name": evidence_name,
            "kind": evidence_kind,
            "status": evidence_status,
            "submission_date": str(submission_date)[:10] if submission_date else None,
            # Azure-backed preview through the existing streaming endpoint;
            # falls back to the Aptem link (requires an Aptem session) if the
            # blob was never fetched.
            "open_url": (
                f"/manual_audit_api/evidence/{evidence_id}/open?learner_id={aptem_id}"
                if has_blob else None
            ),
            "aptem_url": source_file_url,
        })
    return JsonResponse({"items": list(learners.values()), "name_key": name_key})
