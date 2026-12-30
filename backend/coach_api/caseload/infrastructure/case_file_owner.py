"""The coach name shown on a learner's Case File."""
from coach_api.directory.infrastructure.staff import coach_staff_display_name
from coach_api.shared.domain.values import clean_text


def _case_file_owner_name(owner_email, profile):
    return coach_staff_display_name(owner_email) or clean_text(getattr(profile, "coach_name", None)) or "Coach"
