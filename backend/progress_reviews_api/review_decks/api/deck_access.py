"""Who may read or edit a stored deck."""
from login.permissions import auth_gate_enabled, authenticate_request
from progress_reviews_api import mcm, runs, storage
from progress_reviews_api.identity import LearnerIdentityError, identity_for_run
from progress_reviews_api.review_decks.api.request_values import _error
from progress_reviews_api.review_decks.domain.deck_rules import _is_staff
from progress_reviews_api.review_decks.infrastructure.learner_sources import _account_profile_id


def _readable_run(request, review_id):
    """(run, None) for a deck the caller may view, else (None, error)."""
    run = runs.get_run(review_id)
    if not run:
        return None, _error("Review not found.", 404)
    try:
        run_profile_id = int(run["learner_id"])
    except (KeyError, TypeError, ValueError):
        return None, _error("Review learner identity is inconsistent.", 409)
    account = authenticate_request(request)
    # This view can't use @staff_only() -- a learner is allowed through, just
    # restricted to their own deck below -- so it re-checks the same
    # LEARNER_API_REQUIRE_AUTH toggle staff_only/employer_or_staff honour,
    # rather than hard-requiring a session regardless of that toggle.
    if account is None:
        if auth_gate_enabled():
            return None, _error("Authentication required.", 401)
    else:
        # Staff may download any generated deck; learners may download only
        # their own canonical profile's deck.
        actor_profile_id = _account_profile_id(account)
        if account.role == "learner" and actor_profile_id != run_profile_id:
            return None, _error("You do not have permission to perform this action.", 403)
        if account.role != "learner" and not _is_staff(account):
            return None, _error("You do not have permission to perform this action.", 403)
        if run["generation_status"] != "completed":
            owner = (
                run.get("review_kind") == mcm.REVIEW_KIND
                and account.role == "learner"
                and actor_profile_id == run_profile_id
            ) or (
                run.get("review_kind") != mcm.REVIEW_KIND
                and _is_staff(account)
            )
            if not owner:
                return None, _error("This deck has not been saved yet.", 404)
    return run, None


def _authorised_pptx_file(request, review_id):
    """(pptx_file, None) for a deck the caller may read, else (None, error)."""
    _run, error = _readable_run(request, review_id)
    if error:
        return None, error
    pptx_file = runs.get_pptx_file_for_run(review_id)
    if not pptx_file:
        return None, _error("No PPTX file has been generated for this review yet.", 404)
    if not storage.storage_configured():
        return None, _error("PPTX storage is not configured.", 503)
    return pptx_file, None


def _editable_run(request, review_id):
    """(run, identity, account_email, None) for an editable owned deck.

    Ownership follows who runs the meeting: the learner prepares and presents
    their Monthly Coaching Meeting deck, and the coach owns the Progress
    Review deck. Staff can still view an MCM deck, just not change it.
    """
    run = runs.get_run(review_id)
    if not run:
        return None, None, None, _error("Review not found.", 404)
    if run["generation_status"] not in {"draft", "completed"}:
        return None, None, None, _error("Only a generated deck can be edited.", 409)
    try:
        run_identity = identity_for_run(run)
    except LearnerIdentityError:
        return None, None, None, _error("Review learner identity is inconsistent.", 409)
    account = authenticate_request(request)
    if account is None:
        if auth_gate_enabled():
            return None, None, None, _error("Authentication required.", 401)
        return run, run_identity, "system", None
    if run.get("review_kind") == mcm.REVIEW_KIND:
        if account.role != "learner" or _account_profile_id(account) != run_identity.profile_id:
            return None, None, None, _error("Only the learner can edit their Monthly Coaching Meeting slides.", 403)
    elif not _is_staff(account):
        return None, None, None, _error("Only a coach can edit Progress Review slides.", 403)
    return run, run_identity, (getattr(account, "email", "") or "").strip() or "system", None
