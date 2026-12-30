"""What a caseload profile carries beyond the mirror: its source row, training-plan
contract and canonical plan, its retake time choices, and the lean plan prefetches.
"""

from coach_api.shared.infrastructure.log import logger
from django.db import DatabaseError
from django.db import connections
from django.db.models import Prefetch
from learner_api.dashboard_metrics import load_contracts_bulk
from learner_api.models import LearnerProfile
from learner_api.models import LearnerTrainingPlanComponent
from learner_api.models import LearnerTrainingPlanModule
from learner_api.models import LearnerTrainingPlanWeek
from coach_api.profile_reads.infrastructure.source_rows import caseload_source_fields
from coach_api.profile_reads.infrastructure.source_rows import fetch_source_schedule_rows
from coach_api.profile_reads.infrastructure.source_rows import resolve_caseload_source_row


def attach_caseload_source_rows(rows) -> None:
    """Attach each profile's enrolment/commercial source row as `_caseload_source`.

    The source row carries identity the LearnerProfile mirror does not -- the
    schedule fields, and the `aptem_id` that bridges to the audit mirror. The
    lookup is two batched queries for the whole caseload, not one per learner.
    """
    if not rows:
        return
    commercial_rows, enrolment_rows = fetch_source_schedule_rows(rows, fields=caseload_source_fields())
    # The verified training-plan contract is the authoritative source for the
    # programme total and its contractual start/end window.  Keep it attached
    # to the same request-local row as the Created_users source so serializers
    # can consume the API's existing contract projection without another query
    # per learner.
    def row_aptem_id(row, source=None):
        raw = getattr(source, "aptem_id", None) if source is not None else None
        raw = raw if raw not in (None, "") else getattr(row, "aptem_id", None)
        try:
            aptem_id = int(str(raw).strip()) if raw not in (None, "") else None
        except (TypeError, ValueError):
            return None
        return aptem_id if aptem_id and aptem_id > 0 else None

    contract_ids = []
    for row in rows:
        source = resolve_caseload_source_row(
            row,
            commercial_rows=commercial_rows,
            enrolment_rows=enrolment_rows,
        )
        aptem_id = row_aptem_id(row, source)
        if aptem_id and aptem_id > 0:
            contract_ids.append(aptem_id)
    try:
        contracts = load_contracts_bulk(contract_ids)
    except (DatabaseError, TypeError, ValueError) as exc:
        # Contract data is an enrichment.  A temporary contract-table failure
        # must not make the coach caseload unavailable; existing source/profile
        # schedule fallbacks remain valid.
        logger.warning("Could not load caseload training-plan contracts: %s", exc)
        contracts = {}
    source_profiles = []
    for row in rows:
        source = resolve_caseload_source_row(
            row,
            commercial_rows=commercial_rows,
            enrolment_rows=enrolment_rows,
        )
        setattr(row, "_caseload_source", source)
        if source is not None:
            source_profiles.append((source, row))
        # The normalized schema has no approved Coach-RAG persistence. Preserve
        # the response field without fabricating a duplicate learner column.
        setattr(row, "coach_rag", None)
        aptem_id = row_aptem_id(row, source)
        setattr(row, "_caseload_contract", contracts.get(aptem_id) if aptem_id else None)
    # Current module/week and target counters consume the compact normalized
    # hierarchy from the source object. One query serves the whole caseload or
    # page; an empty canonical plan remains explicitly empty.
    # A profile that already holds its prefetched plan tree (the full
    # caseload) builds the same compact plan from it; re-reading the hierarchy
    # cost ~10.9 MB for one 46-learner caseload on Dev.
    from learner_api.learning_plan import (
        install_canonical_training_plan_from_prefetch,
        install_canonical_training_plan_modules_bulk,
        install_plan_removed_videos,
    )
    unread = [
        (source, row) for source, row in source_profiles
        if install_canonical_training_plan_from_prefetch(source, row) is None
    ]
    install_canonical_training_plan_modules_bulk(unread)
    # Learner detail drops videos left with nothing to open; one read marks
    # them for the whole caseload so pacing counts match the learner page.
    install_plan_removed_videos(rows)


def install_caseload_retake_time_choices(rows) -> None:
    """Read every caseload profile's retake time choices in one query.

    ``LearnerProfile.training_plan_progress`` otherwise reads them once per
    learner (~20 queries for one caseload on Dev). The rows and the filter are
    the property's own: choices on the learner's entries whose
    ``retakeTimeChoice`` is set; the property keeps only its persisted entries.
    """
    by_alias: dict[str, dict] = {}
    for row in rows:
        if not isinstance(row, LearnerProfile):
            continue
        entries = getattr(row, "_prefetched_objects_cache", {}).get("progress_entries")
        if entries is None:
            continue
        entries = list(entries)
        if not entries:
            continue
        by_alias.setdefault(entries[0]._state.db or "enrolment", {})[row.pk] = row
    for alias, profiles in by_alias.items():
        connection = connections[alias]
        if connection.vendor == "postgresql":
            extract = "source_payload->>'retakeTimeChoice'"
            previous = "source_payload->>'retakePreviousSeconds'"
        else:
            extract = "json_extract(source_payload,'$.retakeTimeChoice')"
            previous = "json_extract(source_payload,'$.retakePreviousSeconds')"
        learner_ids = list(profiles)
        placeholders = ",".join(["%s"] * len(learner_ids))
        choices = {learner_id: {} for learner_id in learner_ids}
        with connection.cursor() as cursor:
            cursor.execute(
                f'''SELECT learner_id,id,{extract},{previous} FROM "Learner".learner_progress_entries
                    WHERE learner_id IN ({placeholders}) AND {extract} IS NOT NULL''',
                learner_ids,
            )
            for learner_id, ident, mode, before in cursor.fetchall():
                if learner_id in choices:
                    choices[learner_id][ident] = (mode, before)
        for learner_id, profile in profiles.items():
            profile._retake_time_choices = choices[learner_id]


def caseload_plan_prefetches() -> list[Prefetch]:
    """The plan tree with only what ``LearnerProfile.training_plan`` reads.

    Ids, parent keys, curriculum titles and statuses (pacing hides inactive
    weeks/components as learner detail does); ordering still comes from each
    model's Meta. The full rows (every curriculum column) were ~16.8 MB for
    one 46-learner caseload on Dev.
    """
    return [
        Prefetch("plan_modules", queryset=LearnerTrainingPlanModule.objects.only(
            "id", "learner", "curriculum_module", "curriculum_module__title",
        )),
        Prefetch("plan_modules__weeks", queryset=LearnerTrainingPlanWeek.objects.only(
            "id", "plan_module", "curriculum_week", "curriculum_week__title",
            "curriculum_week__status",
        )),
        Prefetch("plan_modules__weeks__components", queryset=LearnerTrainingPlanComponent.objects.only(
            "id", "plan_week", "retired_at", "curriculum_component", "curriculum_component__title",
            "curriculum_component__status",
        )),
    ]
