"""Caseload progress, KSB, hours and attendance metrics."""

from audit_api.last_audit_ledger_views import _connection as audit_connection
from coach_api.attendance.domain.metrics import build_attendance_metrics_from_detail_rows
from coach_api.attendance.infrastructure.kbc import fetch_attendance_data
from coach_api.caseload.application.ksb_details import ksb_target_lookup
from coach_api.caseload.domain.ksb_progress import derive_ksb_status
from coach_api.caseload.domain.learner_rows import latest_learning_activity
from coach_api.caseload.domain.status import build_active_user_risk_flags
from coach_api.caseload.domain.status import determine_active_user_status
from coach_api.caseload.infrastructure.aptem_ids import caseload_aptem_ids
from coach_api.shared.domain.dates import parse_date_value
from coach_api.shared.domain.values import clean_text
from coach_api.shared.domain.values import list_or_empty
from coach_api.shared.domain.values import normalize_email
from coach_api.shared.domain.values import percentage
from coach_api.shared.domain.values import to_number
from coach_api.shared.infrastructure.databases import get_learner_db_alias
from coach_api.shared.infrastructure.log import logger
from coach_api.shared.infrastructure.perf import _coach_perf
from collections import defaultdict
from datetime import date
from datetime import datetime
from django.db import DatabaseError
from django.db import connections
from django.db.utils import ConnectionDoesNotExist
from django.utils import timezone
from learner_api import canonical_learning
from learner_api.attendance import fetch_kbc_attendance_rates
from learner_api.dashboard_metrics import load_accepted_ksb_rows_bulk
from learner_api.dashboard_metrics import load_audit_inputs_bulk
from learner_api.dashboard_metrics import load_contracts_bulk
from learner_api.dashboard_metrics import load_export_links_bulk
from learner_api.dashboard_metrics import load_manual_hours_bulk
from learner_api.dashboard_metrics import load_native_components_bulk
from learner_api.dashboard_metrics import load_native_progress_bulk
from learner_api.dashboard_metrics import load_planned_hours_documents_bulk
from learner_api.dashboard_metrics import load_reflection_submissions_bulk
from learner_api.dashboard_metrics import load_subject_attempts_bulk
from learner_api.dashboard_metrics import read_metrics
from learner_api.ksb_codes import extract_ksb_codes
from learner_api.ksb_codes import normalize_ksb_parent_code
from learner_api.ksb_domain import official_progress_relation
from learner_api.ksb_exclusions import and_not_excluded
from learner_api.learner_detail import otjh_status_from_variance
from learner_api.learning_plan import _effective_plan_ids
from learner_api.models import LearnerProfile
from learner_api.student_activity import load_direct_progress_records_bulk
from learner_api.student_activity_access import student_activity_available
from learner_api.student_activity_data import read_audit_hour_totals_bulk
from learner_api.student_activity_data import read_evidenced_ksb_counts_bulk
from old_otjh.service import ServiceError
from time import perf_counter
from types import SimpleNamespace
import os


def apply_otjh_to_date_metrics(payload: dict, *, today: date | None = None) -> dict:
    """Attach the canonical coach-facing OTJH target and RAG fields.

    ``otjhPlanned`` is the whole-programme plan and ``otjhCompleted`` is the
    active canonical actual.  The dashboard target is the portion of that plan
    due by the business date, paced over the programme window.  These fields
    are emitted by the API so cards, tables, filters and KPI legends do not
    each re-implement the denominator in the browser.

    A missing/invalid programme window stays unavailable. Legacy target fields
    can contain whole-programme totals and cannot supply target-to-date.
    """
    total = to_number(payload.get("otjhPlanned"))

    start = parse_date_value(payload.get("otjhProgrammeStartDate", payload.get("startDate")))
    end = parse_date_value(payload.get("plannedEndDate"))
    start_day = start.date() if isinstance(start, datetime) else start
    end_day = end.date() if isinstance(end, datetime) else end
    current_day = today or timezone.localdate()

    target: float | None = None
    target_source = "unavailable"
    if total > 0 and start_day and end_day and end_day > start_day:
        if current_day < start_day:
            target = 0.0
        elif current_day >= end_day:
            target = total
        else:
            elapsed_days = (current_day - start_day).days
            programme_days = (end_day - start_day).days
            target = max(0.0, min(total, total * elapsed_days / programme_days))
        target_source = "ssot:programme-plan-window"

    actual = to_number(payload.get("otjhCompleted"))
    # Classify the same precision exposed by the API, so a rounded 40h
    # shortfall cannot be labelled >40h by an unrounded intermediate.
    target = round(target, 2) if target is not None else None
    if target is None or payload.get("otjhCompleted") is None:
        status = "unavailable"
        percent = None
        shortfall = None
        delta = None
    else:
        shortfall = round(max(target - actual, 0.0), 2)
        delta = actual - target
        # Keep the frontend boundary exact: >40 is red, >20 is amber.
        status = "at-risk" if shortfall > 40 else "need-attention" if shortfall > 20 else "on-track"
        percent = max(0.0, min(100.0, (actual / target) * 100)) if target > 0 else None

    payload["otjhTargetAsOfToday"] = round(target, 2) if target is not None else None
    payload["otjhProgressAsOfToday"] = round(percent, 2) if percent is not None else None
    payload["otjhShortfallHours"] = round(shortfall, 2) if shortfall is not None else None
    payload["otjhDeltaHours"] = round(delta, 2) if delta is not None else None
    payload["otjhRagStatus"] = status
    payload["otjhRagSource"] = target_source
    return payload


def caseload_dashboard_progress_projections(rows, *, ksb_rows=None) -> dict[int, dict]:
    """Project established KSB fallback and activity metadata in bulk.

    Programme metrics belong exclusively to ``caseload_canonical_metrics``.
    KSB target-code counts remain the established Caseload fallback when the
    activity-point metric is unavailable; a ready canonical KSB metric overlays
    them later. Training-plan activity counts must never be copied here because
    they would overwrite the historical + native population with differently-
    scoped values such as 158 / 133.

    ``ksb_rows`` lets aggregate callers skip the historical KSB fallback for
    learners whose canonical KSB metric is already ready. Latest activity is
    still loaded for every row; only the redundant many-row KSB join is
    narrowed.
    """
    rows = list(rows or [])
    ksb_rows = rows if ksb_rows is None else list(ksb_rows or [])
    fallback_ids = {
        int(row.id) for row in ksb_rows if getattr(row, "id", None) is not None
    }
    completed_codes = caseload_completed_ksb_codes(ksb_rows)
    latest_activities = caseload_latest_learning_activities(rows)
    projections = {}
    for row in rows:
        target_codes = (
            set(ksb_target_lookup(row.ksbs)) if int(row.id) in fallback_ids else set()
        )
        achieved_codes = completed_codes.get(int(row.id), set()) & target_codes
        target_count = len(target_codes)
        completed_count = len(achieved_codes)
        available = target_count > 0
        latest = latest_activities.get(int(row.id)) or {}
        projections[int(row.id)] = {
            "ksbCompleted": completed_count if available else None,
            "ksbTarget": target_count if available else None,
            "ksbStatus": derive_ksb_status(completed_count, target_count) if available else "",
            "ksbProgress": percentage(completed_count, target_count) if available else 0,
            "ksbProgressAvailable": available,
            "lastActivity": latest.get("display"),
            "lastActivityDate": latest.get("date"),
            "lastActivityLabel": latest.get("label"),
        }
    return projections


def caseload_completed_ksb_codes(rows) -> dict[int, set[str]]:
    """Load achieved KSB codes for a caseload without hydrating progress rows."""
    learner_ids = [int(row.id) for row in rows or [] if getattr(row, "id", None) is not None]
    if not learner_ids:
        return {}
    result: dict[int, set[str]] = defaultdict(set)
    alias = get_learner_db_alias()
    from learner_api.progress_cache import rows_by_learner
    with connections[alias].cursor() as cursor:
        # Same statement; each learner's rows come from the shared progress
        # cache when their version is current (learner_api.progress_cache).
        # The caseload's own progress is scoped first (the relation's
        # ``canonical`` form): joining the unscoped relation planned it over
        # every learner and ran past the statement timeout for full caseloads.
        by_learner = rows_by_learner(
            cursor,
            '''WITH canonical AS MATERIALIZED (
                 SELECT p.id,p.learner_id,p.free_course_ref,p.free_component_ref
                 FROM "Learner".learner_progress_entries p
                 WHERE p.learner_id=ANY(%s) AND p.deleted_at IS NULL
                   AND p.passed IS NOT FALSE
                   AND btrim(lower(coalesce(p.kind,''))) <> 'activity_event'
                   AND (btrim(lower(coalesce(p.kind,''))) <> 'quiz' OR p.passed IS TRUE)
               )
               SELECT p.learner_id,k.ksb_code
               FROM canonical p
               JOIN ''' + official_progress_relation(progress_relation='canonical') + ''' k ON k.progress_id=p.id
               WHERE TRUE''' + and_not_excluded('k', connections[alias]),
            learner_ids, 0,
        )
        for learner_rows in by_learner.values():
            for learner_id, raw_code in learner_rows:
                code = normalize_ksb_parent_code(raw_code)
                if code:
                    result[int(learner_id)].add(code)
    return result


def learner_activity_feed_entries(row: LearnerProfile | SimpleNamespace, *, newest_first: bool = False) -> list[dict]:
    activity_reader = getattr(row, "activity_feed_entries", None)
    if callable(activity_reader):
        return [entry for entry in activity_reader(newest_first=newest_first) if isinstance(entry, dict)]
    return [entry for entry in list_or_empty(getattr(row, "activity_feed", [])) if isinstance(entry, dict)]


def caseload_latest_learning_activities(rows) -> dict[int, dict]:
    """Bulk-load at most two latest candidates per learner.

    The previous bulk query removed the HTTP N+1 but still transferred every
    historical progress row to Python. PostgreSQL now picks the newest normal
    progress row and newest feed row for each learner; Python retains the
    established cross-source date/title selection.
    """
    learner_ids = [int(row.id) for row in rows or [] if getattr(row, "id", None) is not None]
    if not learner_ids:
        return {}
    progress_by_learner: dict[int, list[dict]] = defaultdict(list)
    feed_by_learner: dict[int, list[dict]] = defaultdict(list)
    query = '''
        WITH progress_candidates AS (
            SELECT DISTINCT ON (learner_id)
                   learner_id, 'progress' AS source_kind, kind, component_title,
                   submitted_at, started_at, feed_kind, feed_title, feed_occurred_at
              FROM "Learner".learner_progress_entries
             WHERE learner_id = ANY(%s)
               AND COALESCE(kind, '') <> 'activity_event'
               AND COALESCE(submitted_at, started_at) IS NOT NULL
             ORDER BY learner_id, COALESCE(submitted_at, started_at) DESC,
                      entry_order ASC, id ASC
        ),
        feed_candidates AS (
            SELECT DISTINCT ON (learner_id)
                   learner_id, 'feed' AS source_kind, kind, component_title,
                   submitted_at, started_at, feed_kind, feed_title, feed_occurred_at
              FROM "Learner".learner_progress_entries
             WHERE learner_id = ANY(%s)
               AND NULLIF(BTRIM(feed_kind), '') IS NOT NULL
               AND COALESCE(feed_occurred_at, submitted_at) IS NOT NULL
             ORDER BY learner_id, COALESCE(feed_occurred_at, submitted_at) DESC,
                      entry_order ASC, id ASC
        )
        SELECT * FROM progress_candidates
        UNION ALL
        SELECT * FROM feed_candidates
    '''
    with connections[get_learner_db_alias()].cursor() as cursor:
        cursor.execute(query, [learner_ids, learner_ids])
        candidates = cursor.fetchall()

    for (
        learner_id, source_kind, kind, component_title, submitted_at,
        started_at, feed_kind, feed_title, feed_occurred_at,
    ) in candidates:
        profile_id = int(learner_id)
        if source_kind == "progress":
            progress_by_learner[profile_id].append({
                "kind": kind,
                "componentTitle": component_title,
                "submittedAt": submitted_at.isoformat() if submitted_at else "",
                "startedAt": started_at.isoformat() if started_at else "",
            })
        else:
            occurred_at = feed_occurred_at or submitted_at
            feed_by_learner[profile_id].append({
                "kind": feed_kind,
                "title": feed_title or component_title,
                "at": occurred_at.isoformat() if occurred_at else "",
            })

    activities = {}
    for profile_id in set(progress_by_learner) | set(feed_by_learner):
        candidate = latest_learning_activity(
            progress_by_learner.get(profile_id, []),
            feed_by_learner.get(profile_id, []),
        )
        if candidate:
            activities[profile_id] = candidate
    return activities


def caseload_evidenced_ksb_counts(rows) -> dict[int, int]:
    """Evidenced KSB counts for a caseload, keyed by LearnerProfile id.

    The coach surfaces recompute KSB progress per learner from the curriculum
    profile and every progress entry -- about a quarter-second each, which a
    40-learner caseload cannot absorb, and which reads 0 for learners whose
    evidence lives in the audit mirror rather than the LMS training plan. This
    is the same audit KSB mapping the figure is drawn from there, in one query.
    """
    aptem_by_profile = caseload_aptem_ids(rows)
    if not aptem_by_profile:
        return {}
    try:
        with audit_connection().cursor() as cursor:
            counts = read_evidenced_ksb_counts_bulk(cursor, aptem_by_profile.values())
    except (ConnectionDoesNotExist, DatabaseError) as exc:
        # A display upgrade, not a dependency: the caseload still renders.
        logger.warning("Could not read audit KSB counts for caseload: %s", exc)
        return {}
    return {
        profile_id: counts[aptem_id]
        for profile_id, aptem_id in aptem_by_profile.items()
        if aptem_id in counts
    }


def caseload_audit_hour_totals(rows) -> dict[int, dict]:
    """Whole-programme OTJ hours for a caseload, keyed by LearnerProfile id.

    The coach surfaces used to quote `Learner.learners.completed_hours`, which
    only counts time reflected against the LMS training plan. The learner's own
    workspace shows the Audit figures instead (TP Planned from
    "Last_audit".learners, LMS Actual from the accepted manual ledger), so a
    coach and their learner were reading two different numbers for the same
    thing. This pulls the learner-page figures for the whole caseload in one
    query so both sides agree.

    `aptem_id` is not on LearnerProfile; it comes off the enrolment source row
    already attached as `_caseload_source` by fetch_caseload_learner_profiles.
    Learners with no Aptem link, or with no row in the audit mirror, are absent
    from the result and keep their existing figures.
    """
    aptem_by_profile = caseload_aptem_ids(rows)
    if not aptem_by_profile:
        return {}
    try:
        with audit_connection().cursor() as cursor:
            totals = read_audit_hour_totals_bulk(cursor, aptem_by_profile.values())
    except (ConnectionDoesNotExist, DatabaseError) as exc:
        # The caseload must still render on its stored figures if the audit
        # mirror is unreachable -- this is a display upgrade, not a dependency.
        logger.warning("Could not read audit OTJ totals for caseload: %s", exc)
        return {}
    return {
        profile_id: totals[aptem_id]
        for profile_id, aptem_id in aptem_by_profile.items()
        if aptem_id in totals
    }


def caseload_canonical_metrics(rows, *, learner_workspace=False) -> dict[int, dict]:
    """Read the same live programme/KSB/OTJH facts as the learner dashboard.

    Coach list endpoints keep this server-side so clients do not issue one
    request per learner. Individual failures retain that learner's existing
    snapshot without making the rest of the caseload unavailable.
    """
    perf_started = perf_counter()
    work = []
    for row in rows or []:
        source = getattr(row, "_caseload_source", None)
        if source is None:
            continue
        kind = "commercial" if clean_text(getattr(row, "learner_type", "")).casefold() == "commercial" else "apprenticeship"
        work.append((int(row.id), source, kind))
    if not work:
        return {}

    all_work = work
    unavailable_metrics = {
        "migrated": True, "aptem_planned_total": None,
        "programme": {"completed": 0, "total": 0, "percent": None, "status": "unavailable"},
        "otjh": {"historical": None, "new": 0, "actual": None, "completed_actual": None, "planned": None},
        "ksb": {"completed": 0, "total": 0, "percent": None, "status": "unavailable", "codes": []},
        "_ksb_evidence_sources": [],
    }
    enrolment_ids = [int(source.pk) for _, source, _ in all_work]
    try:
        if learner_workspace:
            canonical_by_enrolment = canonical_learning.metrics_bulk(enrolment_ids, learner_workspace=True)
        else:
            canonical_by_enrolment = canonical_learning.metrics_bulk(enrolment_ids)
    except DatabaseError as exc:
        # Keep the established partial-success fallback if the consolidated
        # projection is temporarily unavailable.
        logger.warning("Could not bulk-read canonical coach metrics: %s", exc)
        canonical_by_enrolment = {enrolment_id: None for enrolment_id in enrolment_ids}
    # A missing canonical identity is an unavailable learner, not permission to
    # reconstruct current ownership from Created_users plan JSON. Populate the
    # requested key-space so the established unavailable payload is returned
    # and the retained migration-comparison block below is not entered.
    canonical_by_enrolment = {
        enrolment_id: canonical_by_enrolment.get(enrolment_id)
        for enrolment_id in enrolment_ids
    }
    work = [
        item for item in all_work
        if int(item[1].pk) not in canonical_by_enrolment
    ]
    result = {
        profile_id: canonical_by_enrolment[int(source.pk)] or unavailable_metrics
        for profile_id, source, _kind in all_work
        if int(source.pk) in canonical_by_enrolment
    }
    if not work:
        _coach_perf("dashboard", "canonical_metrics", perf_started, learner_count=len(all_work))
        return result

    enrolment_ids = [int(source.pk) for _, source, _ in work]
    direct_progress = load_direct_progress_records_bulk(enrolment_ids)
    # ``source.pk`` is the canonical internal enrolment identity. ``aptem_id``
    # is only an optional bridge to retained Aptem/audit data: native learners
    # created in this LMS legitimately have no value.  Normalize that bridge
    # once so no Aptem-dependent preload invents an identity or coerces NULL.
    aptem_by_enrolment = {
        int(source.pk): int(str(source.aptem_id).strip())
        for _, source, _ in work
        if student_activity_available(getattr(source, 'aptem_id', None))
    }
    attempt_keys = list(aptem_by_enrolment.items())
    subject_attempts = load_subject_attempts_bulk(attempt_keys)
    manual_hours = load_manual_hours_bulk([aptem for _, aptem in attempt_keys])
    reflection_keys = [(kind, profile_id) for profile_id, _source, kind in work]
    reflection_submissions = load_reflection_submissions_bulk(reflection_keys)
    audit_inputs = load_audit_inputs_bulk([aptem for _, aptem in attempt_keys])
    native_progress = load_native_progress_bulk(enrolment_ids)
    preset_cache = {}
    plan_ids_by_enrolment = {
        int(source.pk): _effective_plan_ids(source, preset_cache)
        for _, source, _ in work
    }
    component_by_module = load_native_components_bulk(
        [module_id for ids in plan_ids_by_enrolment.values() for module_id in ids]
    )
    planned_documents = load_planned_hours_documents_bulk([
        (int(source.pk), kind) for _, source, kind in work
    ])
    contracts = load_contracts_bulk([aptem for _, aptem in attempt_keys])
    accepted_ksb_rows = load_accepted_ksb_rows_bulk([
        (int(source.pk), aptem_by_enrolment[int(source.pk)], kind)
        for _, source, kind in work
        if int(source.pk) in aptem_by_enrolment
    ])
    audit_groups = {
        int(item['group_id'])
        for audit in audit_inputs.values()
        for item in (audit or {}).get('historical', [])
        if item.get('group_id') is not None
    }
    export_links = load_export_links_bulk(audit_groups)

    def load_metrics_inputs(items):
        """Load canonical inputs in one bounded, request-owned DB phase.

        The calculation remains the existing ``read_metrics`` implementation;
        importantly, it is not fanned out into ORM threads.  Django connections
        are thread-local, so the previous per-learner executor multiplied DB
        connections and could nest under the dashboard executor.
        """
        loaded = []
        for item in items:
            profile_id, source, kind = item
            enrolment_id = int(source.pk)
            aptem_id = aptem_by_enrolment.get(enrolment_id)
            audit_input = audit_inputs.get(aptem_id) if aptem_id is not None else None
            try:
                loaded.append((profile_id, read_metrics(
                    source, kind,
                    preloaded={
                        'direct_progress': direct_progress.get(enrolment_id, []),
                        'subject_attempts': subject_attempts.get((enrolment_id, aptem_id), set()) if aptem_id is not None else set(),
                        'manual_hours': manual_hours.get(aptem_id) if aptem_id is not None else None,
                        'reflection_submissions': reflection_submissions.get((kind, str(profile_id)), []),
                        'audit_inputs': audit_input,
                        'historical_metadata_loaded': True,
                        'native_progress': native_progress.get(enrolment_id, []),
                        'effective_plan_ids': plan_ids_by_enrolment.get(enrolment_id, []),
                        'native_components': [
                            item for module_id in plan_ids_by_enrolment.get(enrolment_id, [])
                            for item in component_by_module.get(str(module_id), [])
                        ],
                        'planned_hours_document': planned_documents.get((enrolment_id, kind)),
                        'planned_hours_contract': contracts.get(aptem_id) if aptem_id is not None else None,
                        'aptem_planned_total': (audit_input or {}).get('aptem_planned_total'),
                        'accepted_ksb_rows': accepted_ksb_rows.get(enrolment_id, []),
                        'export_links': [
                            row
                            for group_id in {
                                int(item['group_id'])
                                for item in (audit_input or {}).get('historical', [])
                                if item.get('group_id') is not None
                            }
                            for row in export_links.get(group_id, [])
                        ],
                    },
                )))
                if os.environ.get("COACH_KSB_DIAGNOSTICS") == "1" and profile_id in {315, 316, 318, 319}:
                    metrics = loaded[-1][1] or {}
                    preloaded = {
                        'effective_plan_ids': plan_ids_by_enrolment.get(int(source.pk), []),
                        'native_components': [
                            component
                            for module_id in plan_ids_by_enrolment.get(int(source.pk), [])
                            for component in component_by_module.get(str(module_id), [])
                        ],
                        'native_progress': native_progress.get(int(source.pk), []),
                        'audit_inputs': audit_input,
                    }
                    native_components = preloaded['native_components']
                    audit_input = preloaded['audit_inputs'] or {}
                    historical = audit_input.get('historical') or []
                    native_mapping_count = sum(
                        len(extract_ksb_codes(component.get('ksb_mappings')))
                        for component in native_components
                    )
                    historical_mapping_count = sum(
                        len(extract_ksb_codes(activity.get('ksb_mappings')))
                        for activity in historical
                    )
                    ksb = metrics.get('ksb') or {}
                    logger.info("coach_ksb_diagnostic %s", {
                        'learnerProfileId': profile_id,
                        'effectivePlanIds': preloaded['effective_plan_ids'],
                        'nativeComponentsCount': len(native_components),
                        'nativeKsbMappingsCount': native_mapping_count,
                        'nativeProgressCount': len(preloaded['native_progress']),
                        'auditIdentityReady': bool(audit_input.get('identity')),
                        'historicalActivitiesCount': len(historical),
                        'historicalMappedKsbCount': historical_mapping_count,
                        'activityPointsMissing': ksb.get('reason') == 'activity_points_missing',
                        'historicalActivitiesMissing': ksb.get('reason') == 'historical_activities_missing',
                        'unmappedActivities': ksb.get('unmappedActivities'),
                        'mappedCompleted': ksb.get('mappedCompleted'),
                        'mappedTotal': ksb.get('mappedTotal'),
                        'historicalCompleted': ksb.get('historicalCompleted'),
                        'finalKsbStatus': ksb.get('status'),
                        'finalKsbCompleted': ksb.get('completed'),
                        'finalKsbTotal': ksb.get('total'),
                        'finalKsbPercent': ksb.get('percent'),
                    })
            except (DatabaseError, ValueError, ServiceError) as exc:
                logger.warning("Could not read canonical coach metrics for learner %s: %s", profile_id, exc)
                # Preserve partial-success semantics: one bad learner does not
                # discard metrics already loaded for the rest of the caseload.
        return loaded

    results = load_metrics_inputs(work)
    result.update({profile_id: metrics for profile_id, metrics in results if metrics is not None})
    _coach_perf("dashboard", "canonical_metrics", perf_started, learner_count=len(all_work))
    return result


def caseload_canonical_attendance(rows) -> dict[int, dict]:
    """Return the exact combined attendance summaries used by learner pages."""
    scoped = [
        row for row in rows or []
        if getattr(row, "_caseload_source", None) is not None
    ]
    if not scoped:
        return {}
    from coach_api.attendance_group import group_contracts
    result = {}
    for profile_id, contract in group_contracts(scoped).items():
        counted = [row for row in contract.get("history", []) if row.get("counted")]
        metrics = build_attendance_metrics_from_detail_rows([{
            "session_date": row.get("sessionDate"),
            "session_start_time": row.get("startTime"),
            "attendance_status": row.get("status"),
            "absence_reason": row.get("absenceReason"),
        } for row in counted])
        metrics["attendanceRate"] = contract.get("summary", {}).get("attendanceRate")
        result[int(profile_id)] = metrics
    return result


def caseload_kbc_attendance_rates(rows) -> tuple[dict[int, int], dict[int, dict]]:
    """Return KBC attendance metrics keyed by LearnerProfile id.

    The coach caseload table must use the KBC register for learners that have
    an Aptem identity. Keep the profile-to-Aptem mapping alongside the metrics
    so a learner with no KBC rows is not silently filled from Teams data.
    """
    aptem_by_profile = caseload_aptem_ids(rows)
    if not aptem_by_profile:
        return {}, {}
    try:
        rates = fetch_kbc_attendance_rates(aptem_by_profile.values())
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not read KBC attendance rates for coach caseload: %s", exc)
        rates = {}

    # Some KBC register imports carry a valid email but an empty or legacy ID.
    # Use the same KBC table's email index as a fallback, never the Teams
    # attendance projection.
    email_metrics: dict[str, dict] = {}
    email_keys = [normalize_email(getattr(row, "email", None)) for row in rows or []]
    email_keys = [email for email in email_keys if email]
    if email_keys:
        try:
            email_metrics = fetch_attendance_data(email_keys).get("metrics", {})
        except Exception as exc:  # noqa: BLE001
            logger.warning("Could not read KBC attendance rates by email: %s", exc)

    rows_by_profile = {int(row.id): row for row in rows or []}
    return aptem_by_profile, {
        profile_id: rates.get(str(aptem_id))
        or email_metrics.get(normalize_email(getattr(rows_by_profile[profile_id], "email", None)))
        for profile_id, aptem_id in aptem_by_profile.items()
        if rates.get(str(aptem_id))
        or email_metrics.get(normalize_email(getattr(rows_by_profile[profile_id], "email", None)))
    }


def apply_canonical_learner_metrics(payload: dict, metrics: dict | None, *, learner_workspace=False) -> dict:
    """Overlay the exact learner-profile metrics onto a coach learner row.

    The caseload table and learner case file are two views of the same learner
    facts. The Case File header prefers the canonical planned total, so the
    table must use that same denominator after audit enrichment.
    """
    if not metrics and not learner_workspace:
        return payload
    metrics = metrics or {}
    programme = metrics.get("programme") or {}
    ksb = metrics.get("ksb") or {}
    otjh = metrics.get("otjh") or {}

    canonical_plan = otjh.get("planned")
    # Match buildCoachLearnerCaseFileData's nullish fallback exactly:
    # canonical planned hours first, then learner-detail target hours.
    fallback_plan = payload.get("otjhPlanned")
    if fallback_plan is None:
        fallback_plan = payload.get("otjhTarget")
    if learner_workspace:
        # Overview prefers the Aptem programme plan and shows the canonical
        # actual total, rather than the Case File's completed-only total.
        if metrics.get("aptem_planned_total") is not None:
            canonical_plan = metrics["aptem_planned_total"]
        fallback_plan = None
    resolved_plan = canonical_plan if canonical_plan is not None else fallback_plan
    payload["otjhTarget"] = resolved_plan
    payload["otjhPlanned"] = resolved_plan
    completed_actual = otjh.get("actual") if learner_workspace else otjh.get("completed_actual", otjh.get("actual"))
    if learner_workspace:
        payload["otjhCompleted"] = completed_actual
    elif completed_actual is not None:
        payload["otjhCompleted"] = to_number(completed_actual)
    payload["otjhActual"] = otjh.get("actual")

    payload["programmeCompleted"] = programme.get("completed")
    payload["programmeTarget"] = programme.get("total")
    payload["programmeProgress"] = programme.get("percent")
    payload["programmeProgressAvailable"] = programme.get("status") == "ready"
    payload["componentsCompleted"] = programme.get("completed")
    payload["componentsPlanned"] = programme.get("total")
    payload["activityProgress"] = programme.get("percent")
    payload["activityProgressAvailable"] = programme.get("status") == "ready"
    # Preserve the established fallback when the canonical reader cannot
    # produce a complete KSB population. Dashboard payloads start unavailable,
    # so no ratio is invented here.
    if learner_workspace and ksb.get("status") != "ready":
        payload.update(ksbCompleted=None, ksbTarget=None, ksbProgress=None,
                       ksbProgressAvailable=False, ksbStatus="Unavailable")
    if ksb.get("status") == "ready":
        payload["ksbCompleted"] = ksb.get("completed")
        payload["ksbTarget"] = ksb.get("total")
        payload["ksbProgress"] = ksb.get("percent") or 0
        payload["ksbProgressAvailable"] = True
        payload["ksbStatus"] = derive_ksb_status(ksb.get("completed"), ksb.get("total"))

    target = to_number(payload.get("otjhTarget"))
    actual = to_number(payload.get("otjhCompleted"))
    hours_available = target > 0
    hours_progress = percentage(actual, target) if hours_available else 0
    if metrics.get("migrated"):
        payload["overallProgress"] = programme.get("percent")
        payload["overallProgressAvailable"] = programme.get("status") == "ready"
    else:
        payload["overallProgress"] = hours_progress
        payload["overallProgressAvailable"] = hours_available
    progress_variance = clean_text(payload.get("progressVariance"))
    payload["otjhStatus"] = otjh_status_from_variance(
        actual - target if target > 0 else None
    )
    component_available = programme.get("status") == "ready"
    component_progress = int(round(to_number(programme.get("percent")))) if component_available else 0
    ksb_available = payload["ksbProgressAvailable"]
    ksb_progress = int(round(to_number(payload["ksbProgress"]))) if ksb_available else 0
    payload["status"] = determine_active_user_status(
        program_status=payload.get("rawProgramStatus") or payload.get("enrollmentStatus") or "",
        otjh_status=payload.get("otjhStatus") or "", progress_variance=progress_variance,
        hours_progress=hours_progress, hours_available=hours_available,
        ksb_progress=ksb_progress, ksb_available=ksb_available,
        component_progress=component_progress, component_available=component_available,
    )
    payload["riskFlags"] = build_active_user_risk_flags(
        otjh_status=payload.get("otjhStatus") or "", ksb_status=payload.get("ksbStatus") or "", progress_variance=progress_variance,
        hours_progress=hours_progress, hours_available=hours_available,
        ksb_progress=ksb_progress, ksb_available=ksb_available,
        component_progress=component_progress, component_available=component_available,
    )
    payload["metricsSource"] = "learner-dashboard"
    if metrics.get("migrated"):
        payload["ksbSource"] = "learner-dashboard"
        payload["otjhSource"] = "learner-dashboard"
    return apply_otjh_to_date_metrics(payload)


def apply_audit_hour_totals(payload: dict, totals: dict | None) -> dict:
    """Overlay the Audit OTJ figures on one serialized caseload learner.

    Mirrors the learner workspace's own precedence (workspace/learner/page.tsx):
    the Audit pair replaces completed/planned when present, and the
    cumulative-to-date `otjhTarget` is rescaled by the same ratio so a card
    showing "x% - completed / target" stays internally consistent. A missing
    half of the pair leaves that half untouched.
    """
    if not totals:
        return payload
    planned = totals.get("audit_tp_planned")
    actual = totals.get("audit_lms_actual")
    if actual is not None:
        payload["otjhCompleted"] = actual
    if planned is not None:
        previous_planned = to_number(payload.get("otjhPlanned"))
        previous_target = to_number(payload.get("otjhTarget"))
        # otjhTarget paces the programme plan to the current week, so carry that
        # pacing over to the audit plan rather than dropping back to the whole
        # programme total, which would read as "behind" for everyone.
        #
        # The serializers floor otjhTarget at 1 (`max(..., 1)`), so a stored 1
        # against a larger plan is that placeholder rather than a real to-date
        # figure -- rescaling it would invent a target. Those learners fall back
        # to the whole audit plan, the same denominator their own workspace uses.
        ratio = previous_target / previous_planned if previous_planned > 0 else 0
        paced = previous_target > 1 and 0 < ratio <= 1
        payload["otjhTarget"] = max(round(planned * ratio, 2), 1) if paced else planned
        payload["otjhPlanned"] = planned
    # `overallProgress` is the OTJH-against-target percentage the cards print
    # beside the hours ratio, so it has to be recomputed off the overlaid pair
    # or the two would disagree on the same card.
    payload["overallProgress"] = percentage(payload["otjhCompleted"], payload["otjhTarget"])
    payload["overallProgressAvailable"] = True
    payload["otjhSource"] = "audit"
    return apply_otjh_to_date_metrics(payload)
