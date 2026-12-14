"""Coach staff names and the curriculum groups officially assigned to them."""

from coach_api.shared.domain.values import clean_text
from coach_api.shared.domain.values import normalize_email
from curriculum_api.views import group_authoring_detail_rows
from django.db.models.functions import Lower
from django.db.models.functions import Trim
from learner_api.constants import ACCESS_COACH
from learner_api.models import StaffUser
import re


def coach_staff_display_name(owner_email: str) -> str:
    requested_owner = normalize_email(owner_email)
    if not requested_owner:
        return ""
    try:
        row = (
            StaffUser.objects.annotate(
                staff_email_key=Lower(Trim("email")),
                staff_access_key=Lower(Trim("access")),
            )
            .filter(
                staff_email_key=requested_owner,
                staff_access_key=ACCESS_COACH,
            )
            .only("username")
            .first()
        )
    except Exception:
        # Display-name lookup is optional; coach data must remain available when
        # the staff database is offline, unavailable in tests, or still on a
        # legacy schema.
        return ""
    return clean_text(getattr(row, "username", None))


def staff_assignment_match_key(value: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", "", clean_text(value).casefold())


def fetch_official_assigned_groups(owner_email: str, owner_name: str = "") -> list[dict]:
    """Curriculum-owned group assignments for this coach.

    The official source for a coach holding a delivery group is
    ``curriculum.groups.coach_name``. Learner caseload assignment is deliberately
    separate: a group can be assigned before any learners are allocated to it, so
    this dashboard card must read curriculum's group rows rather than infer
    ownership from active learners.
    """
    display_name = clean_text(owner_name) or coach_staff_display_name(owner_email)
    owner_email = normalize_email(owner_email)
    candidate_keys = {
        staff_assignment_match_key(display_name),
        staff_assignment_match_key(owner_email),
    }
    if owner_email and "@" in owner_email:
        candidate_keys.add(staff_assignment_match_key(owner_email.split("@", 1)[0]))
    candidate_keys.discard("")
    if not candidate_keys:
        return []

    groups = []
    for group in group_authoring_detail_rows():
        coach_name = clean_text(group.get("coach"))
        if staff_assignment_match_key(coach_name) not in candidate_keys:
            continue
        groups.append({
            "id": clean_text(group.get("id")),
            "name": clean_text(group.get("name")) or "Unnamed group",
            "programmeId": clean_text(group.get("programmeId")),
            "programme": clean_text(group.get("programme")) or "--",
            "cohortId": clean_text(group.get("cohortId")),
            "cohort": clean_text(group.get("cohort")) or "--",
            "coach": coach_name,
            "status": clean_text(group.get("status")) or "planned",
            "schedule": clean_text(group.get("schedule")) or "--",
            "startDate": clean_text(group.get("startDate")),
            "endDate": clean_text(group.get("endDate")),
        })
    return sorted(
        groups,
        key=lambda item: (
            item.get("programme", "").casefold(),
            item.get("cohort", "").casefold(),
            item.get("name", "").casefold(),
        ),
    )
