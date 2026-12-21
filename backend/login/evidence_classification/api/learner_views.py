"""Classified learners and one learner's assignments.

Moved from login/admin_evidence.py unchanged.
"""
from django.db import DatabaseError
from django.http import JsonResponse
from django.views.decorators.http import require_GET
from learner_api.aptem_identity import ADMIN_EVIDENCE_IDENTITY_CTES
from login.evidence_classification.api.responses import _error, _paging
from login.evidence_classification.domain.classification_rules import (
    SORTS,
    TEST_LEARNER_ID,
    _assignment_payload,
    _iso,
    _json_list,
    _unclassified_summary,
)
from login.evidence_classification.infrastructure.evidence_reads import (
    LATEST_COMPLETED_RUN,
    _exclusion_source,
    _learner_and_run,
    _manual_source,
    _programme_options,
    _rows,
)
from login.models import ROLE_ADMIN
from login.permissions import require_role


@require_GET
@require_role(ROLE_ADMIN)
def classified_learners(request):
    """Eligible current and proven completed historical learners."""
    page, page_size = _paging(request)
    search = str(request.GET.get("q") or "").strip()
    readiness = str(request.GET.get("portfolioReadiness") or "").strip().lower()
    selection = str(request.GET.get("selection") or "").strip().lower()
    human_verification = str(request.GET.get("humanVerification") or "").strip().lower()

    where = [
        "a.aptem_id <> %s",
    ]
    params = [TEST_LEARNER_ID]
    if search:
        where.append("(a.full_name ILIKE %s OR a.aptem_id::text ILIKE %s)")
        term = f"%{search}%"
        params.extend([term, term])
    programme = str(request.GET.get('programme') or '').strip()
    if programme:
        where.append('''coalesce(nullif(btrim(a.programme_name), ''),
            nullif(btrim(a.group_name), ''), 'Unknown programme') = %s''')
        params.append(programme)
    for key, expression in {
        'found': 'coalesce(run.assignments_found, 0)',
        'evaluated': 'coalesce(run.unique_assignments_evaluated, 0)',
        'selectedCount': 'coalesce(run.assignments_selected, 0) + coalesce(manual_count.total, 0) - coalesce(excluded_count.total, 0)',
    }.items():
        value = request.GET.get(key, '')
        if value != '':
            try:
                count = int(value)
                if count < 0 or count > 2147483647:
                    raise ValueError
            except (TypeError, ValueError):
                return _error(f'{key} must be a non-negative whole number.', 400)
            where.append(f'({expression}) = %s')
            params.append(count)
    if readiness == "not_classified":
        where.append("run.id IS NULL")
    elif readiness:
        where.append("run.portfolio_readiness = %s")
        params.append(readiness)
    if selection == "recommended":
        where.append("coalesce(run.assignments_selected, 0) + coalesce(manual_count.total, 0) - coalesce(excluded_count.total, 0) > 0")
    elif selection == "none":
        where.append("run.id IS NOT NULL AND coalesce(run.assignments_selected, 0) + coalesce(manual_count.total, 0) - coalesce(excluded_count.total, 0) = 0")
    elif selection == "unclassified":
        where.append("run.id IS NULL")
    if human_verification in {"yes", "true", "1"}:
        where.append(
            "run.id IS NOT NULL AND jsonb_typeof(run.human_checks_required) = 'array' "
            "AND jsonb_array_length(run.human_checks_required) > 0"
        )

    try:
        manual_source = _manual_source()
        programmes = _programme_options()
        exclusion_source = _exclusion_source()
    except DatabaseError:
        return _error("Could not load assignment classifications.", 503)
    sql = f"""
        WITH {ADMIN_EVIDENCE_IDENTITY_CTES},
        manual AS ({manual_source}), excluded AS ({exclusion_source})
        SELECT a.aptem_id AS learner_id,
               coalesce(nullif(btrim(a.full_name), ''), 'Learner ' || a.aptem_id::text) AS full_name,
               coalesce(nullif(btrim(a.programme_name), ''),
                        nullif(btrim(a.group_name), ''), 'Unknown programme') AS programme,
               run.id AS run_id, run.assignments_found,
               run.unique_assignments_evaluated,
               coalesce(run.assignments_selected, 0) + coalesce(manual_count.total, 0) - coalesce(excluded_count.total, 0) AS assignments_selected,
               run.portfolio_readiness, run.selection_status,
               run.portfolio_summary, run.human_checks_required,
               run.completed_at,
               source.assignment_slots, source.assignment_files,
               source.accepted_assignment_files, source.referred_assignment_files,
               count(*) OVER () AS total_count
        FROM admin_evidence_identity a
        LEFT JOIN LATERAL ({LATEST_COMPLETED_RUN}) run ON true
        LEFT JOIN (SELECT run_id, learner_id, count(*) AS total FROM manual GROUP BY run_id, learner_id)
          manual_count ON manual_count.run_id = run.id AND manual_count.learner_id = a.aptem_id
        LEFT JOIN (SELECT x.run_id, x.learner_id, count(*) AS total FROM excluded x
            JOIN fetching_evidence.assignment_classification_results r ON r.run_id = x.run_id
              AND r.learner_id = x.learner_id AND r.evidence_id = x.evidence_id
            GROUP BY x.run_id, x.learner_id) excluded_count
          ON excluded_count.run_id = run.id AND excluded_count.learner_id = a.aptem_id
        LEFT JOIN LATERAL (
            SELECT count(DISTINCT e.component_id) FILTER (
                       WHERE lower(coalesce(e.component_name, '')) LIKE '%%assignment%%'
                   ) AS assignment_slots,
                   count(*) FILTER (
                       WHERE lower(coalesce(e.component_name, '')) LIKE '%%assignment%%'
                         AND e.file_blob IS NOT NULL
                   ) AS assignment_files,
                   count(*) FILTER (
                       WHERE lower(coalesce(e.component_name, '')) LIKE '%%assignment%%'
                         AND e.file_blob IS NOT NULL
                         AND lower(coalesce(e.evidence_status, '')) = 'accepted'
                   ) AS accepted_assignment_files,
                   count(*) FILTER (
                       WHERE lower(coalesce(e.component_name, '')) LIKE '%%assignment%%'
                         AND e.file_blob IS NOT NULL
                         AND lower(coalesce(e.evidence_status, '')) = 'referred'
                   ) AS referred_assignment_files
            FROM fetching_evidence.evidence_items e
            WHERE e.learner_id = a.aptem_id
        ) source ON run.id IS NULL
        WHERE {' AND '.join(where)}
        ORDER BY lower(coalesce(a.full_name, '')), a.aptem_id
        LIMIT %s OFFSET %s
    """
    params.extend([page_size, (page - 1) * page_size])
    try:
        rows = _rows(sql, params)
    except DatabaseError:
        return _error("Could not load assignment classifications.", 503)

    total = int(rows[0]["total_count"]) if rows else 0
    results = []
    for row in rows:
        checks = _json_list(row.get("human_checks_required"))
        has_run = row.get("run_id") is not None
        results.append({
            "learnerId": int(row["learner_id"]),
            "fullName": row["full_name"],
            "programme": row["programme"],
            "runId": int(row["run_id"]) if has_run else None,
            "assignmentsFound": int(row.get("assignments_found") or 0),
            "uniqueAssignmentsEvaluated": int(row.get("unique_assignments_evaluated") or 0),
            "assignmentsSelected": int(row.get("assignments_selected") or 0),
            "portfolioReadiness": row.get("portfolio_readiness") if has_run else "not_classified",
            "selectionStatus": row.get("selection_status") if has_run else "not_classified",
            "portfolioSummary": row.get("portfolio_summary") or (_unclassified_summary(row) if not has_run else ""),
            "humanChecksRequired": len(checks),
            "completedAt": _iso(row.get("completed_at")),
            "hasCompletedRun": has_run,
        })
    return JsonResponse({
        "count": total,
        "page": page,
        "pageSize": page_size,
        "results": results,
        "programmes": programmes,
    })


@require_GET
@require_role(ROLE_ADMIN)
def learner_assignments(request, learner_id):
    """Recommended or all assignments for the learner's latest completed run."""
    view = str(request.GET.get("view") or "recommended").strip().lower()
    if view not in {"recommended", "all"}:
        return _error("view must be 'recommended' or 'all'.", 400)
    sort = str(request.GET.get("sort") or ("date" if view == "all" else "rank")).strip().lower()
    if view == "all" and sort not in SORTS:
        return _error("sort must be date, score, component or selected.", 400)
    page, page_size = _paging(request)

    try:
        learner = _learner_and_run(learner_id)
    except DatabaseError:
        return _error("Could not load this learner.", 503)
    if not learner:
        return _error("Active learner not found.", 404)

    run_id = learner.get("run_id")
    if run_id is None:
        return JsonResponse({
            "learner": {
                "learnerId": int(learner["learner_id"]),
                "fullName": learner["full_name"],
                "programme": learner["programme"],
                "runId": None,
                "portfolioReadiness": "not_classified",
                "selectionStatus": "not_classified",
                "portfolioSummary": _unclassified_summary(learner),
                "completedAt": None,
            },
            "view": view, "sort": sort, "count": 0,
            "page": page, "pageSize": page_size, "results": [],
        })

    try:
        manual_source = _manual_source()
        exclusion_source = _exclusion_source()
    except DatabaseError:
        return _error("Could not load classified assignments.", 503)
    selected_only = 'AND ((result.evidence_id IS NOT NULL AND excluded.evidence_id IS NULL) OR manual.evidence_id IS NOT NULL)' if view == 'recommended' else ''
    order = 'coalesce(result.rank, manual.rank) ASC, v.id ASC' if view == 'recommended' else SORTS[sort]
    sql = f"""
            WITH manual_selections AS ({manual_source}), exclusions AS ({exclusion_source})
            SELECT v.evidence_id, v.component_id, v.evidence_name, v.component_name,
                   v.assignment_date, coalesce(result.rank, manual.rank) AS rank,
                   coalesce(result.final_score, v.final_score) AS final_score,
                   coalesce(result.classification, v.classification) AS classification,
                   coalesce(result.audit_readiness, v.audit_readiness) AS audit_readiness,
                   ((result.evidence_id IS NOT NULL AND excluded.evidence_id IS NULL) OR manual.evidence_id IS NOT NULL) AS selected,
                   (excluded.evidence_id IS NOT NULL AND manual.evidence_id IS NULL) AS manually_excluded,
                   (manual.evidence_id IS NOT NULL) AS manually_selected, result.selection_reasons,
                   v.selection_reason, v.reason_not_selected, v.exclusion_reason,
                   result.verified_ksb_codes, result.knowledge_found, result.skills_found,
                   result.behaviours_found, result.key_strengths, result.weaknesses,
                   result.risks, result.workplace_evidence_summary,
                   result.feedback_quality_summary, result.human_verification_required,
                   result.human_verification_reason, v.evaluation,
                   (e.file_blob IS NOT NULL) AS has_file,
                   (e.report_blob IS NOT NULL) AS has_report,
                   count(*) OVER () AS total_count
            FROM fetching_evidence.assignment_classification_evaluations v
            LEFT JOIN fetching_evidence.assignment_classification_results result
              ON result.run_id = v.run_id AND result.learner_id = v.learner_id
             AND result.component_id = v.component_id AND result.evidence_id = v.evidence_id
            LEFT JOIN exclusions excluded ON excluded.run_id = v.run_id AND excluded.learner_id = v.learner_id
              AND excluded.component_id = v.component_id AND excluded.evidence_id = v.evidence_id
            LEFT JOIN manual_selections manual
              ON manual.run_id = v.run_id AND manual.learner_id = v.learner_id
             AND manual.component_id = v.component_id AND manual.evidence_id = v.evidence_id
            JOIN fetching_evidence.evidence_items e
              ON e.evidence_id = v.evidence_id AND e.learner_id = v.learner_id
            WHERE v.run_id = %s AND v.learner_id = %s
            {selected_only}
            ORDER BY {order}
            LIMIT %s OFFSET %s
        """
    try:
        rows = _rows(sql, [run_id, learner_id, page_size, (page - 1) * page_size])
    except DatabaseError:
        return _error("Could not load classified assignments.", 503)

    return JsonResponse({
        "learner": {
            "learnerId": int(learner["learner_id"]),
            "fullName": learner["full_name"],
            "programme": learner["programme"],
            "runId": int(run_id),
            "portfolioReadiness": learner.get("portfolio_readiness") or "",
            "selectionStatus": learner.get("selection_status") or "",
            "portfolioSummary": learner.get("portfolio_summary") or "",
            "completedAt": _iso(learner.get("completed_at")),
        },
        "view": view,
        "sort": sort,
        "count": int(rows[0]["total_count"]) if rows else 0,
        "page": page,
        "pageSize": page_size,
        "results": [_assignment_payload(row, learner_id) for row in rows],
    })
