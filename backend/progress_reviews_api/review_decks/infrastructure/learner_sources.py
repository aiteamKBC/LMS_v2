"""Learner lookups behind the deck endpoints: Curriculum programme id and canonical learner identities."""
import logging

from progress_reviews_api.identity import LearnerIdentityError, identity_from_enrolment_id

logger = logging.getLogger('progress_reviews_api.views')


def _curriculum_programme_id(source):
    """The learner's curriculum.programmes id, so the Progress Review cadence
    comes from that programme's own Review template rather than the legacy
    12-week constant.

    None when the name does not resolve, or when Curriculum cannot be reached
    at all -- ``_interval`` then falls back exactly as it did before, so a
    lookup problem costs the pack its Curriculum cadence, never the pack.
    """
    try:
        from coach_api.reviews.infrastructure.templates import resolve_curriculum_programme_id

        return resolve_curriculum_programme_id(getattr(source, "programme", None))
    except Exception:
        logger.warning("Could not resolve the Curriculum programme for a Progress Review pack.", exc_info=True)
        return None


def _boundary_identity(request, enrolment_id):
    identity = getattr(request, "progress_review_learner_identity", None)
    if identity is not None and identity.enrolment_id == int(enrolment_id):
        return identity
    return identity_from_enrolment_id(enrolment_id)


def _account_profile_id(account):
    if account is None or account.role != "learner":
        return None
    try:
        return identity_from_enrolment_id(account.subject_id).profile_id
    except LearnerIdentityError:
        return None
