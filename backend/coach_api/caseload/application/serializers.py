"""Caseload learner and case-file payloads."""

from coach_api.caseload.application.ksb_details import build_ksb_completed_details
from coach_api.caseload.application.ksb_details import completed_ksb_codes
from coach_api.caseload.application.ksb_details import ksb_target_lookup
from coach_api.caseload.application.metrics import learner_activity_feed_entries
from coach_api.caseload.application.otjh import build_otjh_completed_entries
from coach_api.caseload.application.otjh import expected_otjh_from_batch
from coach_api.caseload.domain.ksb_progress import count_completed_components
from coach_api.caseload.domain.ksb_progress import count_planned_components
from coach_api.caseload.domain.ksb_progress import derive_completed_evidence_count
from coach_api.caseload.domain.ksb_progress import derive_evidence_count
from coach_api.caseload.domain.ksb_progress import derive_ksb_status
from coach_api.caseload.domain.ksb_progress import summarize_ksb_breakdown
from coach_api.caseload.domain.learner_rows import apply_latest_learning_activity
from coach_api.caseload.domain.learner_rows import caseload_profile_start_date
from coach_api.caseload.domain.learner_rows import caseload_schedule_values
from coach_api.caseload.domain.learner_rows import latest_learning_activity
from coach_api.caseload.domain.status import build_active_user_risk_flags
from coach_api.caseload.domain.status import determine_active_user_status
from coach_api.caseload.domain.status import format_coach_rag_value
from coach_api.caseload.domain.status import get_lms_row_program_status
from coach_api.caseload.domain.status import normalize_program_status
from coach_api.shared.domain.dates import format_date
from coach_api.shared.domain.values import build_initials
from coach_api.shared.domain.values import clean_text
from coach_api.shared.domain.values import list_or_empty
from coach_api.shared.domain.values import normalize_email
from coach_api.shared.domain.values import normalize_person_name
from coach_api.shared.domain.values import percentage
from coach_api.shared.domain.values import to_number
from coach_api.shared.infrastructure.log import logger
from learner_api.active_users import components_target_to_date
from learner_api.active_users import current_curriculum_ksb_items_for_learner
from learner_api.active_users import current_week_label
from coach_api.caseload.application.plan_pacing import plan_pacing_source
from learner_api.learner_detail import refresh_learner_otjh_snapshot
from learner_api.models import EnrolmentUser
from learner_api.models import LearnerProfile
from learner_api.student_activity_access import student_activity_available
from types import SimpleNamespace
import re


def serialize_case_file_shell(profile, source) -> dict:
    from coach_api.serializers.learner_profile import serialize_learner_profile_shell
    payload = serialize_learner_profile_shell(
        profile,
        source,
        canonical_start_date=caseload_profile_start_date(SimpleNamespace(_caseload_source=source)),
        clean_text=clean_text,
        format_date=format_date,
        student_activity_available=student_activity_available,
        format_coach_rag_value=format_coach_rag_value,
    )
    # Use the same learner/source window as the dashboard, independently of
    # the recorded learner dates displayed in the profile header.
    from coach_api.selectors.otjh import learner_programme_window
    schedule_start, schedule_end = learner_programme_window(profile, source)
    payload["profile"]["otjhProgrammeStartDate"] = format_date(schedule_start) if schedule_start else None
    payload["profile"]["otjhProgrammeEndDate"] = format_date(schedule_end) if schedule_end else None
    return payload


def caseload_curriculum_ksbs(rows) -> dict[int, list[dict]]:
    """Programme KSB items for many caseload rows, read once per programme.

    Mirrors ``current_curriculum_ksb_items_for_learner``: a pinned learner
    (``standard_ref``) keeps its own prefetched standard and a learner with no
    programme id keeps the per-learner name lookup, so neither is returned
    here. Everyone else depends only on the programme id, which the
    per-learner call read again for every row (two queries each). Each row
    gets its own copy of the items.
    """
    from copy import deepcopy
    from learner_api.active_users import _fetch_ksb_items_for_programme

    by_programme: dict = {}
    result: dict[int, list[dict]] = {}
    for row in rows:
        if getattr(row, "standard_ref", None):
            continue
        source_row = getattr(row, "_caseload_source", None)
        programme_id = getattr(row, "programme_id", None) or getattr(source_row, "programme_id", None)
        if not programme_id:
            continue
        if programme_id not in by_programme:
            by_programme[programme_id] = _fetch_ksb_items_for_programme(programme_id)
        result[id(row)] = deepcopy(by_programme[programme_id])
    return result


def serialize_caseload_learner(
    row: LearnerProfile | SimpleNamespace,
    *,
    refresh_live_snapshots: bool = True,
    expected_otjh_by_component_id: dict[str, float] | None = None,
    curriculum_ksbs: list[dict] | None = None,
    expected_otjh_batch: SimpleNamespace | None = None,
) -> dict:
    live_snapshot = {}
    source_row = getattr(row, "_caseload_source", None)
    if refresh_live_snapshots:
        if callable(getattr(row, "save", None)) and hasattr(row, "training_plan_progress"):
            try:
                # Keep coach-facing caseload cards aligned with the live learner
                # detail OTJ calculation instead of stale stored snapshot values.
                if source_row is None and getattr(row, "enrolment_id", None):
                    source_row = EnrolmentUser.all_learners.filter(pk=row.enrolment_id).first()
                live_snapshot = refresh_learner_otjh_snapshot(row, source=source_row)
            except Exception as exc:
                logger.warning(
                    "Could not refresh live OTJ snapshot for learner %s: %s",
                    getattr(row, "id", None),
                    exc,
                )

    progress_entries = [entry for entry in list_or_empty(row.training_plan_progress) if isinstance(entry, dict)]
    activity_entries = learner_activity_feed_entries(row)
    latest_activity = latest_learning_activity(progress_entries, activity_entries)
    if expected_otjh_by_component_id is None and expected_otjh_batch is not None:
        # The caseload-wide read; None (this learner's own read) when it did
        # not look up every component id these entries name.
        expected_otjh_by_component_id = expected_otjh_from_batch(
            expected_otjh_batch,
            [entry.get("componentId") for entry in progress_entries],
        )
    otjh_completed_entries = build_otjh_completed_entries(
        progress_entries,
        activity_entries,
        row.training_plan,
        expected_by_id=expected_otjh_by_component_id,
    )
    planned_components = int(live_snapshot.get("componentsPlanned") or count_planned_components(row.training_plan))
    completed_components = count_completed_components(progress_entries)
    component_available = planned_components > 0
    component_progress = percentage(completed_components, planned_components) if component_available else 0

    schedule_planned, schedule_start, schedule_end = caseload_schedule_values(row)
    profile_start = caseload_profile_start_date(row)
    target_hours_value = (
        clean_text(row.target_hours)
        or clean_text(row.minimum_hours)
        or clean_text(schedule_planned)
    )
    hours_available = bool(clean_text(row.completed_hours) or target_hours_value)
    hours_progress = percentage(row.completed_hours, target_hours_value) if target_hours_value else 0

    if curriculum_ksbs is None:
        curriculum_ksbs = current_curriculum_ksb_items_for_learner(
            row,
            source=source_row,
            training_plan=getattr(row, "training_plan", None),
        )
    target_ksbs = curriculum_ksbs or row.ksbs
    target_ksb_lookup = ksb_target_lookup(target_ksbs)
    target_ksb_codes = set(target_ksb_lookup)
    completed_codes = completed_ksb_codes(progress_entries, activity_entries)
    ksb_completed_details = build_ksb_completed_details(
        target_ksbs,
        completed_codes,
        progress_entries,
        activity_entries,
        row.training_plan,
    )
    ksb_available = bool(target_ksb_codes)
    completed_target_codes = completed_codes & target_ksb_codes
    ksb_completed = len(completed_target_codes) if ksb_available else None
    ksb_target = len(target_ksb_codes) if ksb_available else None
    ksb_progress = percentage(ksb_completed, ksb_target) if ksb_available else 0
    ksb_status = derive_ksb_status(ksb_completed, ksb_target)
    ksb_breakdown = summarize_ksb_breakdown(target_ksb_codes, completed_codes)

    progress_variance = clean_text(row.progress_variance)
    otjh_status = clean_text(row.otjh_status)
    program_status = get_lms_row_program_status(row)
    performance_status = determine_active_user_status(
        program_status=program_status,
        otjh_status=otjh_status,
        progress_variance=progress_variance,
        hours_progress=hours_progress,
        hours_available=hours_available,
        ksb_progress=ksb_progress,
        ksb_available=ksb_available,
        component_progress=component_progress,
        component_available=component_available,
    )
    risk_flags = build_active_user_risk_flags(
        otjh_status=otjh_status,
        ksb_status=ksb_status,
        progress_variance=progress_variance,
        hours_progress=hours_progress,
        hours_available=hours_available,
        ksb_progress=ksb_progress,
        ksb_available=ksb_available,
        component_progress=component_progress,
        component_available=component_available,
    )

    cohort_name = clean_text(row.cohort) or "--"
    group_name = clean_text(row.group) or "--"
    programme_name = clean_text(
        getattr(source_row, "programme", None) or getattr(row, "programme", None),
    ) or "--"
    cohort_id = re.sub(r"[^a-z0-9]+", "-", cohort_name.lower()).strip("-") or "unassigned"
    # Same 'commercial'/'apprenticeship' discriminator learner_detail.py keys its
    # lookup on (see learner_calendar_source_identity above) — surfaced here so
    # the coach case file can request the learner's real detail record directly
    # instead of racing both kinds and silently rendering whichever answers first.
    learner_type = "commercial" if clean_text(getattr(row, "learner_type", "")).casefold() == "commercial" else "apprenticeship"
    # row.id is this LearnerProfile's own pk -- a different, disjoint sequence
    # from enrolment."Created_users".id (see LearnerProfile.enrolment_id's
    # docstring). /learner_api/learner-detail/<kind>/<pk>/ queries the latter
    # table directly, so callers that only had row.id would 404 against it.
    enrolment_id = str(row.enrolment_id) if getattr(row, "enrolment_id", None) else None
    pacing = plan_pacing_source(row)
    current_week = current_week_label(pacing)
    components_target = components_target_to_date(pacing)

    return apply_latest_learning_activity({
        "id": str(row.id),
        "name": clean_text(row.username) or "Unknown learner",
        "initials": build_initials(row.username),
        "learnerType": learner_type,
        "enrolmentId": enrolment_id,
        "currentModule": current_week["module"] if current_week else None,
        "currentWeek": current_week["week"] if current_week else None,
        "componentsTargetToDate": components_target,
        "employer": "--",
        "programme": programme_name,
        "cohortId": cohort_id,
        "cohortName": cohort_name,
        "group": group_name,
        "status": performance_status,
        "enrollmentStatus": normalize_program_status(program_status),
        "riskFlags": risk_flags,
        "overallProgress": hours_progress,
        "overallProgressAvailable": hours_available,
        "attendanceRate": component_progress,
        "attendanceRateAvailable": component_available,
        "componentsCompleted": completed_components,
        "componentsPlanned": planned_components,
        "otjhCompleted": to_number(row.completed_hours),
        "otjhTarget": max(to_number(target_hours_value) if target_hours_value else 1, 1),
        "otjhMinimum": to_number(row.minimum_hours),
        "otjhPlanned": to_number(schedule_planned),
        "otjhCompletedEntries": otjh_completed_entries,
        "otjhCompletedEntryCount": len(otjh_completed_entries),
        "otjhProgressHours": clean_text(row.progress_hours) or "--",
        "otjhStatus": otjh_status,
        "ksbCompleted": ksb_completed,
        "ksbTarget": ksb_target,
        "ksbStatus": ksb_status,
        "ksbProgress": ksb_progress,
        "ksbProgressAvailable": ksb_available,
        "ksbCompletedDetails": ksb_completed_details,
        "ksbCompletedDetailCount": len(ksb_completed_details),
        "knowledgeCompleted": ksb_breakdown["knowledge"]["completed"],
        "knowledgeTarget": ksb_breakdown["knowledge"]["target"],
        "knowledgeProgress": ksb_breakdown["knowledge"]["progress"],
        "skillsCompleted": ksb_breakdown["skills"]["completed"],
        "skillsTarget": ksb_breakdown["skills"]["target"],
        "skillsProgress": ksb_breakdown["skills"]["progress"],
        "behavioursCompleted": ksb_breakdown["behaviours"]["completed"],
        "behavioursTarget": ksb_breakdown["behaviours"]["target"],
        "behavioursProgress": ksb_breakdown["behaviours"]["progress"],
        "evidenceCount": derive_evidence_count(progress_entries, activity_entries),
        "evidenceCompletedCount": derive_completed_evidence_count(progress_entries, activity_entries),
        "evidenceCountAvailable": bool(progress_entries or activity_entries),
        "nextCoaching": "--",
        "nextReview": "--",
        "lastContact": "--",
        "lastPr": None,
        "lastMcm": None,
        "lastAttendanceDate": "--",
        "lastProgressReview": "--",
        "lastReview": "--",
        "lastCoachingSession": "--",
        "lastSubmittedEvidence": "--",
        "recentFlag": risk_flags[0] if risk_flags else None,
        "email": clean_text(row.email) or None,
        "employerEmail": None,
        "employerPhone": None,
        "progressVariance": progress_variance or "--",
        "startDate": profile_start,
        "displayStartDate": format_date(profile_start),
        "displayEndDate": format_date(getattr(getattr(row, "_caseload_source", None), "learner_end_date", None)),
        "otjhProgrammeStartDate": format_date(schedule_start),
        "gatewayReviewDate": format_date(getattr(row, "gateway_review_date", None)),
        "plannedEndDate": format_date(schedule_end),
        "coachName": clean_text(row.coach_name) or None,
        "coachEmail": clean_text(row.coach_email) or None,
        "rawProgramStatus": program_status or "--",
        "coachRag": format_coach_rag_value(getattr(row, "coach_rag", None)),
    }, latest_activity)


def serialize_caseload_dashboard_learner(row: LearnerProfile | SimpleNamespace, *, include_plan=True) -> dict:
    """Serialize only the fields the coach dashboard needs immediately."""
    schedule_planned, schedule_start, schedule_end = caseload_schedule_values(row)
    profile_start = caseload_profile_start_date(row)
    target_hours_value = (
        clean_text(getattr(row, "target_hours", None))
        or clean_text(getattr(row, "minimum_hours", None))
        or clean_text(schedule_planned)
    )
    hours_available = bool(clean_text(getattr(row, "completed_hours", None)) or target_hours_value)
    hours_progress = percentage(getattr(row, "completed_hours", None), target_hours_value) if target_hours_value else 0
    otjh_status = clean_text(getattr(row, "otjh_status", None))
    progress_variance = clean_text(getattr(row, "progress_variance", None))
    program_status = get_lms_row_program_status(row)
    performance_status = determine_active_user_status(
        program_status=program_status,
        otjh_status=otjh_status,
        progress_variance=progress_variance,
        hours_progress=hours_progress,
        hours_available=hours_available,
        ksb_progress=0,
        ksb_available=False,
        component_progress=0,
        component_available=False,
    )
    risk_flags = build_active_user_risk_flags(
        otjh_status=otjh_status,
        ksb_status="",
        progress_variance=progress_variance,
        hours_progress=hours_progress,
        hours_available=hours_available,
        ksb_progress=0,
        ksb_available=False,
        component_progress=0,
        component_available=False,
    )
    cohort_name = clean_text(getattr(row, "cohort", None)) or "--"
    group_name = clean_text(getattr(row, "group_name", None)) or "--"
    programme_name = clean_text(getattr(row, "programme", None)) or cohort_name
    cohort_id = re.sub(r"[^a-z0-9]+", "-", cohort_name.lower()).strip("-") or "unassigned"
    learner_type = "commercial" if clean_text(getattr(row, "learner_type", "")).casefold() == "commercial" else "apprenticeship"
    enrolment_id = str(row.enrolment_id) if getattr(row, "enrolment_id", None) else None
    # Canonical plan + profile start date, as learner detail paces it. The plan
    # comes from the source row's installed normalized plan, or the caller's
    # prefetched plan tree -- never a per-learner lazy load.
    pacing = plan_pacing_source(row) if include_plan else None
    current_week = current_week_label(pacing) if include_plan else None
    components_target = components_target_to_date(pacing) if include_plan else None

    return {
        "id": str(row.id),
        "name": clean_text(row.username) or "Unknown learner",
        "initials": build_initials(row.username),
        "learnerType": learner_type,
        "enrolmentId": enrolment_id,
        "currentModule": current_week["module"] if current_week else None,
        "currentWeek": current_week["week"] if current_week else None,
        "componentsTargetToDate": components_target,
        "employer": "--",
        "cohortId": cohort_id,
        "cohortName": cohort_name,
        "programme": programme_name,
        "group": group_name,
        "status": performance_status,
        "enrollmentStatus": normalize_program_status(program_status),
        "riskFlags": risk_flags,
        "overallProgress": hours_progress,
        "overallProgressAvailable": hours_available,
        # Placeholder until apply_attendance_summary overlays the one
        # canonical attendance figure below. Never a fake 0: a learner whose
        # attendance enrichment failed or has no register must read as
        # unavailable, not as "0% attendance".
        "attendanceRate": None,
        "attendanceRateAvailable": False,
        "attendancePresent": None,
        "attendanceSessions": None,
        "attendanceAbsent": None,
        "attendanceLastSession": None,
        "attendanceLastSessionDate": None,
        "otjhCompleted": to_number(getattr(row, "completed_hours", None)),
        "otjhTarget": max(to_number(target_hours_value) if target_hours_value else 1, 1),
        "otjhMinimum": to_number(getattr(row, "minimum_hours", None)),
        "otjhPlanned": to_number(schedule_planned),
        "otjhProgressHours": clean_text(getattr(row, "progress_hours", None)) or "--",
        "otjhStatus": otjh_status,
        "ksbCompleted": None,
        "ksbTarget": None,
        "ksbStatus": "",
        "ksbProgress": 0,
        "ksbProgressAvailable": False,
        "evidenceCount": 0,
        "evidenceCompletedCount": 0,
        "evidenceCountAvailable": False,
        "nextCoaching": "--",
        "nextReview": "--",
        "lastContact": "--",
        "lastPr": None,
        "lastMcm": None,
        "recentFlag": risk_flags[0] if risk_flags else None,
        "email": clean_text(getattr(row, "email", None)) or None,
        "progressVariance": progress_variance or "--",
        "startDate": profile_start,
        "displayStartDate": format_date(profile_start),
        "displayEndDate": format_date(getattr(getattr(row, "_caseload_source", None), "learner_end_date", None)),
        "otjhProgrammeStartDate": format_date(schedule_start),
        "gatewayReviewDate": format_date(getattr(row, "gateway_review_date", None)),
        "plannedEndDate": format_date(schedule_end),
        "rawProgramStatus": program_status or "--",
    }


def build_caseload_matchers(rows: list[LearnerProfile | SimpleNamespace]) -> tuple[set[str], set[str]]:
    learner_emails: set[str] = set()
    learner_names: set[str] = set()

    for row in rows:
        email = normalize_email(getattr(row, "email", None))
        name = normalize_person_name(getattr(row, "username", None))
        if email:
            learner_emails.add(email)
        if name:
            learner_names.add(name)

    return learner_emails, learner_names
