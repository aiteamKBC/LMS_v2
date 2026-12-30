"""One coach's caseload: the full, paged, dashboard, timetable and attendance profile
reads, the case-file shell, the active learners and the owner's display name.
"""

from coach_api.withdrawn_visibility import is_withdrawn_programme_status
from coach_api.attendance.domain.metrics import ATTENDANCE_INCLUDED_STATUSES
from coach_api.caseload.domain.status import get_lms_row_program_status
from coach_api.caseload.domain.status import normalize_program_status
from coach_api.directory.infrastructure.staff import coach_staff_display_name
from coach_api.shared.domain.values import clean_text
from coach_api.shared.domain.values import normalize_email
from coach_api.shared.infrastructure.databases import get_learner_db_alias
from django.db.models import Prefetch
from django.db.models.functions import Lower
from django.db.models.functions import Trim
from learner_api.models import EnrolmentUser
from learner_api.models import LearnerProfile
from learner_api.models import LearnerProgressKsb
from learner_api.models import learner_activity_events_relation_exists
from types import SimpleNamespace
from coach_api.profile_reads.infrastructure.source_enrichment import attach_caseload_source_rows
from coach_api.profile_reads.infrastructure.source_enrichment import caseload_plan_prefetches
from coach_api.profile_reads.infrastructure.source_rows import fetch_source_schedule_rows
from coach_api.profile_reads.infrastructure.source_rows import resolve_caseload_source_row


def fetch_caseload_learner_profiles(owner_email: str) -> list[LearnerProfile | SimpleNamespace]:
    requested_owner = normalize_email(owner_email)
    learner_alias = get_learner_db_alias()
    prefetches = [
        # Programme/cohort/group labels are read for every row (source choice,
        # serializer): one query per relation instead of three lazy reads per
        # learner (138 queries for a 46-learner caseload on Dev).
        "programme_record",
        "cohort_record",
        "group_record",
        "ksb_standard__definitions",
        *caseload_plan_prefetches(),
        # The progress serializer reads code/description/source/weight from
        # each KSB link, never its legacy_definition_snapshot JSON (~8.8 MB
        # for one 46-learner caseload on Dev).
        Prefetch(
            "progress_entries__ksb_links",
            queryset=LearnerProgressKsb.objects.defer("legacy_definition_snapshot"),
        ),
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
    # The serializer reads the source row's placement labels too; resolve
    # every enrolment bridge in one query, with the same ambiguity check as
    # the per-learner lookup it replaces.
    from learner_api.placement_links import with_placements
    with_placements([
        row._caseload_source for row in rows
        if isinstance(getattr(row, "_caseload_source", None), EnrolmentUser)
    ])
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
            "start_date", "learner_start_date", "end_date", "gateway_review_date", "learner_type",
            "enrolment_id", "aptem_id",
        )
        if clean_text(row.username)
    }
    rows = [rows_by_id[profile_id] for profile_id in profile_ids if profile_id in rows_by_id]
    attach_caseload_source_rows(rows)
    return rows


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
            "learner_start_date",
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


def fetch_caseload_learner_ids(owner_email: str) -> set[int]:
    """Return only the caseload learner ids, without the dashboard datasets.

    ``fetch_caseload_dashboard_profiles`` prefetches KSB, plan and activity
    rows for the whole caseload; a caller that needs nothing but membership
    must not pay for them (see ``fetch_caseload_timetable_profiles``).
    ``username`` is a property over ``full_name``, so the same emptiness
    filter is applied here and caseload membership is unchanged.
    """
    rows = (
        LearnerProfile.objects.annotate(coach_email_key=Lower(Trim("coach_email")))
        .filter(coach_email_key=normalize_email(owner_email))
        .values_list("id", "full_name")
    )
    return {int(learner_id) for learner_id, full_name in rows if clean_text(full_name)}


def fetch_caseload_timetable_profiles(owner_email: str, *, learner_id: int | None = None) -> list[LearnerProfile]:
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
            "lifecycle_status", "coach_name", "coach_email", "start_date", "learner_start_date", "end_date",
            "gateway_review_date", "learner_type", "enrolment_id", "aptem_id",
        )
        .order_by("full_name", "id")
    )
    if learner_id is not None:
        queryset = queryset.filter(pk=learner_id).select_related(
            'programme_record', 'cohort_record', 'group_record')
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
            "coach_name", "coach_email", "start_date", "learner_start_date", "end_date",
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
            "learner_start_date",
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
            "learner_start_date",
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


def fetch_owner_name(owner_email: str, fallback: str = "Coach") -> str:
    staff_name = coach_staff_display_name(owner_email)
    if staff_name:
        return staff_name
    active_rows = fetch_owner_active_learner_profiles(owner_email)
    return next(
        (clean_text(row.coach_name) for row in active_rows if clean_text(row.coach_name)),
        fallback,
    )
