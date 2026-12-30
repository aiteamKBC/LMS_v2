"""Monthly Coaching Meeting deck endpoints."""
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from login.permissions import authenticate_request
from progress_reviews_api import mcm, runs
from progress_reviews_api.identity import LearnerIdentityError
from progress_reviews_api.permissions import (
    canonical_learner_self_only,
    canonical_learner_self_or_staff,
)
from progress_reviews_api.review_decks.api.request_values import (
    _current_email,
    _error,
    _json_body,
    _meeting_date,
    _parse_date_param,
)
from progress_reviews_api.review_decks.application.deck_generation import _generate_for_learner
from progress_reviews_api.review_decks.domain.deck_rules import GenerationError, _programme_window
from progress_reviews_api.review_decks.infrastructure.learner_sources import (
    _boundary_identity,
    _curriculum_programme_id,
)
from progress_reviews_api.review_pack import build_review_pack


@canonical_learner_self_or_staff(kwarg="learner_id")
def mcm_pack(request, learner_id):
    if request.method != "GET":
        return _error("Method not allowed.", 405)
    meeting_date = _meeting_date(request)
    if meeting_date is None:
        return _error("meeting_date is required (YYYY-MM-DD).", 400)
    learner_identity = _boundary_identity(request, learner_id)
    _start, _end, _kind, source = _programme_window(learner_identity)
    period = mcm.build_mcm_period(meeting_date, programme_id=_curriculum_programme_id(source))
    try:
        pack_data = build_review_pack(learner_identity, period, generated_by=_current_email(request))
    except LearnerIdentityError:
        return _error(f"No learner found with id {learner_id}.", 404)
    return JsonResponse(mcm.label_pack(pack_data))


@canonical_learner_self_or_staff(kwarg="learner_id")
def mcm_latest_run(request, learner_id):
    if request.method != "GET":
        return _error("Method not allowed.", 405)
    meeting_date = _meeting_date(request)
    if meeting_date is None:
        return _error("meeting_date is required (YYYY-MM-DD).", 400)
    learner_identity = _boundary_identity(request, learner_id)
    account = authenticate_request(request)
    include_draft = (
        request.GET.get("include_draft") == "1"
        and account is not None
        and account.role == "learner"
        and getattr(request, "progress_review_actor_profile_id", None) == learner_identity.profile_id
    )
    row = (runs.get_latest_run_for_period if include_draft else runs.get_latest_completed_run_for_period)(
        learner_identity.profile_id, meeting_date, review_kind=mcm.REVIEW_KIND,
    )
    if not row:
        return JsonResponse({"exists": False})
    return JsonResponse({
        "exists": True,
        "reviewId": row["id"],
        "generationStatus": row["generation_status"],
        "generatedAt": row["generated_at"].isoformat() if row["generated_at"] else None,
        "revisionSource": row.get("revision_source") or "generated",
    })


@csrf_exempt
@canonical_learner_self_only(kwarg="learner_id")
def mcm_generate(request, learner_id):
    if request.method != "POST":
        return _error("Method not allowed.", 405)
    payload = _json_body(request)
    if payload is None:
        return _error("Invalid JSON body.", 400)
    meeting_date = _parse_date_param(payload.get("meeting_date"))
    if meeting_date is None:
        return _error("meeting_date is required (YYYY-MM-DD).", 400)
    try:
        result = _generate_for_learner(
            learner_id, review_date=meeting_date, generated_by=_current_email(request), review_kind=mcm.REVIEW_KIND,
            save_as_draft=True,
        )
    except GenerationError as exc:
        return _error(exc.message, exc.status)
    return JsonResponse(result, status=201)
