"""Deck rules: generation errors, file-name slugs, deck labels, review periods of a run, staff roles, programme window and upload limits."""
from progress_reviews_api import mcm
from progress_reviews_api.period import ReviewPeriod
from progress_reviews_api.review_pack import _parse_date


class GenerationError(Exception):
    def __init__(self, message, status):
        super().__init__(message)
        self.message = message
        self.status = status


def _slugify(value: str) -> str:
    slug = "".join(ch if ch.isalnum() else "-" for ch in (value or "")).strip("-").lower()
    while "--" in slug:
        slug = slug.replace("--", "-")
    return slug or "learner"


def _programme_window(learner_identity):
    """Programme window for one already validated canonical identity."""
    source = learner_identity.source
    profile = learner_identity.profile
    # The learner's OWN date wins. LearnerProfile.start_date is the profile
    # mirror, which active_users.mirror_learner_placement stamps with the
    # COHORT delivery window on every placement edit -- reading it first made
    # a learner who started on the 10th get review periods counted from their
    # cohort's 3rd, while their coach calendar counted from the 10th. Same
    # preference order as coach_api.views.resolve_schedule_window.
    start = _parse_date(getattr(source, "start_date", None)) or _parse_date(getattr(profile, "start_date", None))
    end = (
        _parse_date(getattr(profile, "end_date", None))
        or _parse_date(getattr(source, "end_date", None))
        or _parse_date(getattr(source, "apprenticeship_end_date", None))
        or _parse_date(getattr(source, "practical_period_end_date", None))
    )
    return start, end, learner_identity.learner_kind, source


def _deck_label(review_kind):
    return mcm.REVIEW_LABEL if review_kind == mcm.REVIEW_KIND else "Progress Review"


STAFF_ROLES = {"staff", "admin", "super-admin", "coach"}


def _is_staff(account):
    return account.role != "learner" and (getattr(account, "is_staff", False) or account.role in STAFF_ROLES)


MAX_EDIT_IMAGE_BYTES = 10 * 1024 * 1024
MAX_UPLOADED_PPTX_BYTES = 50 * 1024 * 1024


def _period_of(run) -> ReviewPeriod:
    return ReviewPeriod(
        review_number=run["review_number"],
        review_date=run["review_date"],
        review_period_start=run["review_period_start"],
        review_period_end=run["review_period_end"],
        action_period_start=run["action_period_start"],
        action_period_end=run["action_period_end"],
    )


def _image_content_type(data: bytes) -> str:
    return "image/png" if data[:8] == b"\x89PNG\r\n\x1a\n" else "image/jpeg"
