"""The learner dashboard's live programme, KSB and OTJH facts for a whole caseload, read in
bulk; one learner's failure keeps the rest.
"""

import os
from coach_api.shared.domain.values import clean_text
from coach_api.shared.infrastructure.log import logger
from coach_api.shared.infrastructure.perf import _coach_perf
from old_otjh.service import ServiceError
from time import perf_counter

from django.db import DatabaseError
from learner_api import canonical_learning
from learner_api.dashboard_metrics import (
    load_accepted_ksb_rows_bulk,
    load_audit_inputs_bulk,
    load_contracts_bulk,
    load_export_links_bulk,
    load_manual_hours_bulk,
    load_native_components_bulk,
    load_native_progress_bulk,
    load_planned_hours_documents_bulk,
    load_reflection_submissions_bulk,
    load_subject_attempts_bulk,
    read_metrics,
)
from learner_api.ksb_codes import extract_ksb_codes
from learner_api.learning_plan import _effective_plan_ids
from learner_api.student_activity import load_direct_progress_records_bulk
from learner_api.student_activity_access import student_activity_available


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
