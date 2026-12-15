"""Learner profile reads for a coach's caseload and their Aptem schedule source rows."""

from coach_api.withdrawn_visibility import is_withdrawn_programme_status
from coach_api.attendance.domain.metrics import ATTENDANCE_INCLUDED_STATUSES
from coach_api.caseload.domain.learner_rows import profile_prefers_apprenticeship_source
from coach_api.caseload.domain.status import get_lms_row_program_status
from coach_api.caseload.domain.status import normalize_program_status
from coach_api.directory.infrastructure.staff import coach_staff_display_name
from coach_api.shared.domain.values import clean_text
from coach_api.shared.domain.values import normalize_email
from coach_api.shared.infrastructure.databases import get_learner_db_alias
from coach_api.shared.infrastructure.log import logger
from django.db import DatabaseError
from django.db.models.functions import Lower
from django.db.models.functions import Trim
from learner_api.dashboard_metrics import load_contracts_bulk
from learner_api.models import CommercialUser
from learner_api.models import EnrolmentUser
from learner_api.models import LearnerProfile
from learner_api.models import learner_activity_events_relation_exists
from types import SimpleNamespace


def attach_caseload_source_rows(rows) -> None:
    """Attach each profile's enrolment/commercial source row as `_caseload_source`.

    The source row carries identity the LearnerProfile mirror does not -- the
    schedule fields, and the `aptem_id` that bridges to the audit mirror. The
    lookup is two batched queries for the whole caseload, not one per learner.
    """
    if not rows:
        return
    commercial_rows, enrolment_rows = fetch_source_schedule_rows(rows)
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
    from learner_api.learning_plan import install_canonical_training_plan_modules_bulk
    install_canonical_training_plan_modules_bulk(source_profiles)


def fetch_caseload_learner_profiles(owner_email: str) -> list[LearnerProfile | SimpleNamespace]:
    requested_owner = normalize_email(owner_email)
    learner_alias = get_learner_db_alias()
    prefetches = [
        "ksb_standard__definitions",
        "plan_modules__weeks__components",
        "progress_entries__ksb_links",
        "progress_entries__quiz_answers__correct_answers",
        "progress_entries__quiz_answers__chosen_answers",
    ]
    # Legacy relations are prefetched only where they still exist. A queryset
    # prefetch of a dropped table raises before LearnerProfile's own tolerant
    # accessors can fall back, which turned the whole caseload into a 500.
    if learner_activity_events_relation_exists(learner_alias):
        prefetches.append("activity_events")
    queryset = (
        LearnerProfile.objects.annotate(coach_email_key=Lower(Trim("coach_email")))
        .filter(coach_email_key=requested_owner)
        .prefetch_related(*prefetches)
        .order_by("full_name", "id")
    )
    rows = [
        row
        for row in queryset
        if clean_text(row.username)
    ]
    attach_caseload_source_rows(rows)
    return rows


def fetch_caseload_learner_profiles_by_ids(owner_email: str, profile_ids: list[int]):
    """Load the lean canonical profile shell for one authorised page only.

    Programme, KSB, OTJH, attendance and recent-activity values are overlaid
    by the existing bulk readers in ``coach_caseload``. Prefetching every
    progress entry and nested quiz answer here duplicated those readers and
    made a five-row page exceed the database statement timeout.
    """
    if not profile_ids:
        return []
    requested_owner = normalize_email(owner_email)
    rows_by_id = {
        int(row.id): row
        for row in LearnerProfile.objects.annotate(coach_email_key=Lower(Trim("coach_email"))).filter(
            coach_email_key=requested_owner, id__in=profile_ids,
        ).only(
            "id", "full_name", "email", "programme_id", "programme_status",
            "cohort_id", "group_id", "lifecycle_status", "completed_hours",
            "target_hours", "minimum_hours", "planned_hours", "progress_hours",
            "progress_variance", "otjh_status", "coach_name", "coach_email",
            "start_date", "end_date", "gateway_review_date", "learner_type",
            "enrolment_id", "aptem_id",
        )
        if clean_text(row.username)
    }
    rows = [rows_by_id[profile_id] for profile_id in profile_ids if profile_id in rows_by_id]
    attach_caseload_source_rows(rows)
    return rows


def fetch_all_learner_profiles(programme: str | None = None, cohort: str | None = None) -> list[LearnerProfile]:
    """Every learner with a resolved enrolment id, prefetched exactly like
    `fetch_caseload_learner_profiles` but WITHOUT the single-coach filter —
    for the engagement app's roster-wide analytics (attendance-risk /
    learner-engagement pages, the command-centre charts), which need every
    learner, not one coach's caseload.

    `enrolment_id` is the bridge to the engagement points economy's
    `learner_id` (== `Created_users.id` == `account.subject_id`) — see
    `LearnerProfile.enrolment_id` (models.py:500). A profile with no
    enrolment_id can't be attributed to an engagement learner_id, so it's
    excluded here (mirrors the same skip already applied in
    `learner_api.active_users.save_progress_record`'s points-award hook).
    """
    learner_alias = get_learner_db_alias()
    prefetches = [
        "ksb_standard__definitions",
        "plan_modules__weeks__components",
        "progress_entries__ksb_links",
        "progress_entries__quiz_answers__correct_answers",
        "progress_entries__quiz_answers__chosen_answers",
    ]
    if learner_activity_events_relation_exists(learner_alias):
        prefetches.append("activity_events")

    queryset = LearnerProfile.objects.exclude(enrolment_id__isnull=True).prefetch_related(*prefetches)
    # Programme/cohort names are properties of the profile's own placement ids,
    # so match the name in curriculum and filter those id columns.
    from coach_api.caseload_placement import placement_ids_named
    if programme:
        queryset = queryset.filter(programme_id__in=placement_ids_named("programme_id", programme, queryset.db))
    if cohort:
        queryset = queryset.filter(cohort_id__in=placement_ids_named("cohort_id", cohort, queryset.db))
    queryset = queryset.order_by("full_name", "id")

    return [row for row in queryset if clean_text(row.username)]


def _all_learner_profile_prefetches(learner_alias) -> list[str]:
    """The same relations `fetch_all_learner_profiles` prefetches."""
    prefetches = [
        "ksb_standard__definitions",
        "plan_modules__weeks__components",
        "progress_entries__ksb_links",
        "progress_entries__quiz_answers__correct_answers",
        "progress_entries__quiz_answers__chosen_answers",
    ]
    if learner_activity_events_relation_exists(learner_alias):
        prefetches.append("activity_events")
    return prefetches


def all_learner_profile_keys(programme: str | None = None, cohort: str | None = None) -> list[tuple[int, int]]:
    """(profile id, enrolment id) of exactly the learners
    `fetch_all_learner_profiles` returns, in the same order, without loading
    the profiles or anything they prefetch."""
    queryset = LearnerProfile.objects.exclude(enrolment_id__isnull=True)
    # Same placement-id filter as `fetch_all_learner_profiles`: the profile
    # holds programme/cohort ids, not names.
    from coach_api.caseload_placement import placement_ids_named
    if programme:
        queryset = queryset.filter(programme_id__in=placement_ids_named("programme_id", programme, queryset.db))
    if cohort:
        queryset = queryset.filter(cohort_id__in=placement_ids_named("cohort_id", cohort, queryset.db))
    queryset = queryset.order_by("full_name", "id")
    return [
        (int(profile_id), enrolment_id)
        for profile_id, enrolment_id, full_name in queryset.values_list("id", "enrolment_id", "full_name")
        if clean_text(full_name)  # LearnerProfile.username is full_name
    ]


def iter_learner_profile_batches(profile_ids: list[int], batch_size: int = 200):
    """The profiles for `profile_ids`, prefetched like `fetch_all_learner_profiles`,
    in batches of `batch_size`, in the given order. Only one batch (its
    progress history, plan and KSBs) is in memory at a time, so a whole-roster
    read no longer holds every learner's history at once (C8, Dec 2026)."""
    learner_alias = get_learner_db_alias()
    prefetches = _all_learner_profile_prefetches(learner_alias)
    batch_size = max(1, int(batch_size))
    for start in range(0, len(profile_ids), batch_size):
        chunk = profile_ids[start:start + batch_size]
        rows_by_id = {
            int(row.id): row
            for row in LearnerProfile.objects.filter(id__in=chunk).prefetch_related(*prefetches)
        }
        yield [
            rows_by_id[profile_id] for profile_id in chunk
            if profile_id in rows_by_id and clean_text(rows_by_id[profile_id].username)
        ]


def fetch_caseload_dashboard_profiles(owner_email: str) -> list[LearnerProfile]:
    """Return a lean learner snapshot for the coach dashboard first paint."""
    requested_owner = normalize_email(owner_email)
    queryset = (
        LearnerProfile.objects.annotate(coach_email_key=Lower(Trim("coach_email")))
        .filter(coach_email_key=requested_owner)
        .only(
            "id",
            "full_name",
            "email",
            # programme/cohort/group_name are properties resolved from these ids.
            "programme_id",
            "programme_status",
            "cohort_id",
            "group_id",
            "lifecycle_status",
            "completed_hours",
            "target_hours",
            "minimum_hours",
            "planned_hours",
            "progress_hours",
            "progress_variance",
            "otjh_status",
            "coach_name",
            "coach_email",
            "start_date",
            "end_date",
            "gateway_review_date",
            "learner_type",
            "enrolment_id",
            "aptem_id",
        )
        .order_by("full_name", "id")
    )
    rows = [row for row in queryset if clean_text(row.username)]
    attach_caseload_source_rows(rows)
    return rows


def fetch_caseload_timetable_profiles(owner_email: str) -> list[LearnerProfile]:
    """Load only identity and review-schedule fields needed by the timetable.

    The dashboard loader also prefetches KSB evidence, quiz answers and learner
    activity. Reusing it here made every meetings page pay for those unrelated
    datasets and could exceed the database statement timeout before a single
    review event was returned.
    """
    requested_owner = normalize_email(owner_email)
    queryset = (
        LearnerProfile.objects.annotate(coach_email_key=Lower(Trim("coach_email")))
        .filter(coach_email_key=requested_owner)
        .only(
            "id", "full_name", "email", "programme_id",
            "programme_status", "cohort_id", "group_id",
            "lifecycle_status", "coach_name", "coach_email", "start_date", "end_date",
            "gateway_review_date", "learner_type", "enrolment_id", "aptem_id",
        )
        .order_by("full_name", "id")
    )
    rows = [row for row in queryset if clean_text(row.username)]
    # Calendar projection needs identity, schedule and PR contacts, not full
    # training plans, evidence or dashboard contract metrics. Keep the source
    # request-local so review generation can reuse the same identity snapshot.
    commercial_rows, enrolment_rows = fetch_source_schedule_rows(rows, fields=(
        "id", "learner_type", "aptem_id", "start_date", "end_date",
        "learner_start_date", "learner_end_date", "apprenticeship_end_date",
        "practical_period_end_date", "employer_id", "line_manager",
        "employer", "organization", "contacts",
    ))
    for row in rows:
        row._caseload_source = resolve_caseload_source_row(
            row, commercial_rows=commercial_rows, enrolment_rows=enrolment_rows,
        )
    return rows


def fetch_case_file_shell(owner_email: str, learner_id: int):
    """Load one coach-owned learner and its stable enrolment source only."""
    requested_owner = normalize_email(owner_email)
    profile = (
        LearnerProfile.objects.annotate(coach_email_key=Lower(Trim("coach_email")))
        .filter(id=learner_id, coach_email_key=requested_owner)
        .only(
            "id", "full_name", "email", "enrolment_id", "aptem_id", "learner_type",
            "programme_id", "programme_status", "cohort_id", "group_id", "lifecycle_status",
            "coach_name", "coach_email", "start_date", "end_date",
            "gateway_review_date",
        )
        .first()
    )
    if profile is None or is_withdrawn_programme_status(profile.programme_status):
        return None, None
    source = None
    if profile.enrolment_id:
        source = (
            EnrolmentUser.all_learners.filter(pk=profile.enrolment_id)
            .only(
                "id", "aptem_id", "learner_type", "username", "email", "programme_id",
                "programme_status", "cohort_id", "group_id", "employer", "coach_name",
                "coach_email", "start_date", "learner_start_date", "learner_end_date", "end_date",
                "apprenticeship_end_date", "practical_period_end_date",
            )
            .first()
        )
    profile.coach_rag = None
    return profile, source


def fetch_attendance_caseload_rows(owner_email: str, *, learner_id: str | None = None, include_plan: bool = True) -> list[LearnerProfile]:
    requested_owner = normalize_email(owner_email)
    queryset = LearnerProfile.objects.annotate(coach_email_key=Lower(Trim("coach_email"))).filter(
        coach_email_key=requested_owner,
    )
    if learner_id:
        queryset = queryset.filter(id=learner_id)
    queryset = (
        queryset
        .only(
            "id",
            "full_name",
            "email",
            "programme_id",
            "programme_status",
            "cohort_id",
            "group_id",
            "completed_hours",
            "target_hours",
            "minimum_hours",
            "planned_hours",
            "lifecycle_status",
            "coach_name",
            "coach_email",
            "learner_type",
            "enrolment_id",
            "aptem_id",
            "start_date",
            "end_date",
        )
        .order_by("full_name", "id")
    )
    if include_plan:
        queryset = queryset.prefetch_related("plan_modules__weeks__components")
    rows: list[LearnerProfile] = []
    for row in queryset:
        if not clean_text(row.username):
            continue
        if normalize_program_status(get_lms_row_program_status(row)) not in ATTENDANCE_INCLUDED_STATUSES:
            continue
        rows.append(row)
    return rows


def fetch_owner_active_learner_profiles(owner_email: str) -> list[LearnerProfile]:
    requested_owner = normalize_email(owner_email)
    queryset = (
        LearnerProfile.objects.annotate(coach_email_key=Lower(Trim("coach_email")))
        .filter(lifecycle_status="active", coach_email_key=requested_owner)
        .only(
            "id",
            "full_name",
            "email",
            "programme_id",
            "cohort_id",
            "group_id",
            "coach_name",
            "coach_email",
            "start_date",
            "end_date",
            "gateway_review_date",
            "minimum_hours",
            "planned_hours",
            "completed_hours",
            "target_hours",
            "otjh_status",
            "programme_status",
            "lifecycle_status",
            "learner_type",
            "enrolment_id",
            "aptem_id",
        )
        .order_by("full_name", "id")
    )
    return [row for row in queryset if clean_text(row.username)]


def fetch_source_schedule_rows(
    learners: list[LearnerProfile | SimpleNamespace],
    *, fields: tuple[str, ...] | None = None,
) -> tuple[dict[int, CommercialUser], dict[int, EnrolmentUser]]:
    """Map profile ids to Created_users rows using stable enrolment ids."""
    if not learners:
        return {}, {}

    profile_ids_by_enrolment = {
        int(getattr(learner, "enrolment_id")): int(learner.id)
        for learner in learners
        if getattr(learner, "id", None) is not None
        and getattr(learner, "enrolment_id", None) is not None
    }
    if not profile_ids_by_enrolment:
        return {}, {}

    from coach_api.services.dashboard.timing import dashboard_stage

    # Evaluate inside the measured boundary. QuerySet construction does not
    # touch Postgres and cannot detect a broken SSL connection.
    with dashboard_stage("source_schedule_query") as stats:
        source_query = EnrolmentUser.all_learners.filter(pk__in=profile_ids_by_enrolment)
        if fields is not None:
            source_query = source_query.only(*fields)
        source_rows = list(source_query)
        stats["row_count"] = len(source_rows)

    commercial_rows = {}
    enrolment_rows = {}
    for row in source_rows:
        profile_id = profile_ids_by_enrolment.get(int(row.id))
        if profile_id is None:
            continue
        if clean_text(row.learner_type).casefold() == "commercial":
            commercial_rows[profile_id] = row
        else:
            enrolment_rows[profile_id] = row
    return commercial_rows, enrolment_rows


def resolve_caseload_source_row(
    learner: LearnerProfile | SimpleNamespace,
    *,
    commercial_rows: dict[int, CommercialUser] | None = None,
    enrolment_rows: dict[int, EnrolmentUser] | None = None,
) -> CommercialUser | EnrolmentUser | None:
    learner_id = getattr(learner, "id", None)
    if learner_id is None:
        return None
    if commercial_rows is None and enrolment_rows is None:
        commercial_rows, enrolment_rows = fetch_source_schedule_rows([learner])
    commercial_rows = commercial_rows or {}
    enrolment_rows = enrolment_rows or {}
    commercial_row = commercial_rows.get(learner_id)
    enrolment_row = enrolment_rows.get(learner_id)
    if profile_prefers_apprenticeship_source(learner):
        return enrolment_row or commercial_row
    return commercial_row or enrolment_row


def learner_calendar_source_identity(
    learner: LearnerProfile | SimpleNamespace,
    *,
    commercial_rows: dict[int, CommercialUser] | None = None,
    enrolment_rows: dict[int, EnrolmentUser] | None = None,
) -> tuple[str, int] | None:
    source = resolve_caseload_source_row(
        learner,
        commercial_rows=commercial_rows,
        enrolment_rows=enrolment_rows,
    )
    if source is None or not getattr(source, "id", None):
        return None
    kind = "commercial" if clean_text(getattr(source, "learner_type", "")).casefold() == "commercial" else "apprenticeship"
    return kind, int(source.id)


def build_learner_profile_map(rows: list[LearnerProfile]) -> dict[int, LearnerProfile]:
    learner_profile_map: dict[int, LearnerProfile] = {}
    for row in rows:
        try:
            learner_id = int(getattr(row, "id", 0) or 0)
        except (TypeError, ValueError):
            continue
        if learner_id > 0:
            learner_profile_map[learner_id] = row
    return learner_profile_map


def fetch_owner_name(owner_email: str, fallback: str = "Coach") -> str:
    staff_name = coach_staff_display_name(owner_email)
    if staff_name:
        return staff_name
    active_rows = fetch_owner_active_learner_profiles(owner_email)
    return next(
        (clean_text(row.coach_name) for row in active_rows if clean_text(row.coach_name)),
        fallback,
    )
