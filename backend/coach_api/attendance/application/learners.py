"""Which learners the attendance page shows and how their source rows are placed."""

from coach_api.attendance.domain.metrics import ATTENDANCE_INCLUDED_STATUSES
from coach_api.caseload.domain.status import get_lms_row_program_status
from coach_api.caseload.domain.status import normalize_program_status
from coach_api.caseload.infrastructure.aptem_ids import resolve_effective_aptem_ids
from coach_api.shared.domain.values import build_initials
from coach_api.shared.domain.values import clean_text
from coach_api.shared.domain.values import percentage
from coach_api.shared.domain.values import to_number
from curriculum_api.catalogue.infrastructure.authoring_schema_runtime import GROUPS_TABLE
from curriculum_api.catalogue.infrastructure.authoring_runtime import authoring_fetch_all
from learner_api.active_users import components_target_to_date
from learner_api.active_users import current_week_label
from coach_api.caseload.application.plan_pacing import plan_pacing_source
from learner_api.models import LearnerProfile


def apply_curriculum_attendance_placements(learners: list[dict], rows, *, groups=None) -> None:
    """Resolve non-Aptem caseload placements without changing learner ownership.

    Curriculum and attendance share LearnerProfile identities. Legacy placements
    may carry names alone; resolve those only within their programme and cohort,
    and only when exactly one curriculum group matches. Existing ids take priority.
    This enriches the overview response only, without rewriting stored placements.
    """
    rows = list(rows)
    rows_by_id = {str(row.id): row for row in rows}
    aptem_ids, conflicts = resolve_effective_aptem_ids(rows)
    eligible = [learner for learner in learners
                if int(learner['id']) not in aptem_ids
                and int(learner['id']) not in conflicts]
    if not eligible:
        return
    groups = authoring_fetch_all(GROUPS_TABLE, ensure_tables=False) if groups is None else groups
    for learner in eligible:
        row = rows_by_id.get(str(learner['id']))
        if row is None:
            continue
        matches = []
        for group in groups:
            if clean_text(group.get('status')).casefold() in {'archived', 'deleted'}:
                continue
            group_id = clean_text(learner.get('groupId'))
            programme_id = clean_text(learner.get('programmeId'))
            cohort_id = clean_text(getattr(row, 'cohort_id', None))
            if group_id:
                if group_id != clean_text(group.get('group_id')):
                    continue
            elif clean_text(learner.get('groupName')).casefold() != clean_text(group.get('group_name')).casefold():
                continue
            if programme_id:
                if programme_id != clean_text(group.get('programme_id')):
                    continue
            elif clean_text(learner.get('programmeName')).casefold() != clean_text(group.get('programme_name')).casefold():
                continue
            if cohort_id:
                if cohort_id != clean_text(group.get('cohort_id')):
                    continue
            elif not group_id and clean_text(learner.get('cohortName')).casefold() != clean_text(group.get('cohort_name')).casefold():
                continue
            if clean_text(group.get('group_id')) and clean_text(group.get('programme_id')):
                matches.append(group)
        if len(matches) != 1:
            continue
        group = matches[0]
        learner.update({
            'programmeId': clean_text(group.get('programme_id')),
            'programmeName': clean_text(group.get('programme_name')),
            'groupId': clean_text(group.get('group_id')),
            'groupName': clean_text(group.get('group_name')),
            'group': clean_text(group.get('group_name')),
        })


def should_include_in_attendance_page(learner: dict) -> bool:
    return learner["enrollmentStatus"] in ATTENDANCE_INCLUDED_STATUSES


def serialize_attendance_source_learner(row: LearnerProfile) -> dict:
    target_hours_value = (
        clean_text(row.target_hours)
        or clean_text(row.minimum_hours)
        or clean_text(row.planned_hours)
    )
    hours_available = bool(clean_text(row.completed_hours) or target_hours_value)
    hours_progress = percentage(row.completed_hours, target_hours_value) if target_hours_value else 0
    programme_name = clean_text(getattr(row, "programme", None)) or "--"
    cohort_name = clean_text(getattr(row, "cohort", None)) or "--"
    group_name = clean_text(getattr(row, "group_name", None)) or "--"
    program_status = get_lms_row_program_status(row)
    learner_type = "commercial" if clean_text(getattr(row, "learner_type", "")).casefold() == "commercial" else "apprenticeship"
    enrolment_id = str(row.enrolment_id) if getattr(row, "enrolment_id", None) else None
    pacing = plan_pacing_source(row)
    current_week = current_week_label(pacing)
    components_target = components_target_to_date(pacing)

    return {
        "id": str(row.id),
        "name": clean_text(row.username) or "Unknown learner",
        "initials": build_initials(row.username),
        "learnerType": learner_type,
        "enrolmentId": enrolment_id,
        "currentModule": current_week["module"] if current_week else None,
        "currentWeek": current_week["week"] if current_week else None,
        "componentsTargetToDate": components_target,
        "email": clean_text(row.email) or None,
        "employer": "--",
        "programmeName": programme_name,
        "programmeId": clean_text(getattr(row, "programme_id", None)) or None,
        "cohortName": cohort_name,
        "group": group_name,
        "groupName": group_name,
        "groupId": clean_text(getattr(row, "group_id", None)) or None,
        "enrollmentStatus": normalize_program_status(program_status),
        "overallProgress": hours_progress,
        "overallProgressAvailable": hours_available,
        "otjhCompleted": to_number(row.completed_hours),
        "otjhTarget": max(to_number(target_hours_value) if target_hours_value else 1, 1),
        "otjhPlanned": to_number(row.planned_hours),
        "ksbProgress": 0,
        "ksbProgressAvailable": False,
        "coachName": clean_text(row.coach_name) or None,
        "coachEmail": clean_text(row.coach_email) or None,
        "rawProgramStatus": program_status or "--",
    }
