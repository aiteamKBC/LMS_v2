"""Progress Review endpoints: active learners, periods, pack, latest run, generate and bulk-generate."""
import logging
from datetime import date

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from login.permissions import authenticate_request, staff_only
from progress_reviews_api import runs
from progress_reviews_api.identity import LearnerIdentityError
from progress_reviews_api.period import iter_review_periods, resolve_review_period
from progress_reviews_api.permissions import canonical_learner_self_or_staff
from progress_reviews_api.review_decks.api.request_values import (
    _current_email,
    _error,
    _json_body,
    _parse_date_param,
)
from progress_reviews_api.review_decks.application.deck_generation import _generate_for_learner
from progress_reviews_api.review_decks.domain.deck_rules import (
    GenerationError,
    _is_staff,
    _programme_window,
)
from progress_reviews_api.review_decks.infrastructure.learner_sources import (
    _boundary_identity,
    _curriculum_programme_id,
)
from progress_reviews_api.review_pack import build_review_pack

logger = logging.getLogger('progress_reviews_api.views')


@staff_only()
def active_learners(request):
    if request.method != "GET":
        return _error("Method not allowed.", 405)
    from learner_api.models import LearnerProfile

    rows = (
        LearnerProfile.objects.filter(lifecycle_status="active")
        .only("id", "enrolment_id", "full_name", "email", "programme_id", "coach_name", "cohort_id", "group_id", "start_date", "end_date")
        .order_by("full_name")
    )
    results = []
    for row in rows:
        name = (row.full_name or "").strip()
        if not name or not row.enrolment_id:
            continue
        results.append({
            "learnerId": row.enrolment_id,
            "fullName": name,
            "email": row.email,
            "programme": row.programme,
            "coach": row.coach_name,
            "cohort": row.cohort,
            "group": row.group_name,
            "startDate": row.start_date.isoformat() if row.start_date else None,
            "endDate": row.end_date.isoformat() if row.end_date else None,
        })
    return JsonResponse({"results": results})


@canonical_learner_self_or_staff(kwarg="learner_id")
def periods(request, learner_id):
    if request.method != "GET":
        return _error("Method not allowed.", 405)
    learner_identity = _boundary_identity(request, learner_id)
    start, end, _kind, source = _programme_window(learner_identity)
    if start is None:
        return _error("This learner has no programme start date recorded.", 422)
    results = [
        item.to_dict()
        for item in iter_review_periods(
            start, end, today=date.today(), programme_id=_curriculum_programme_id(source),
        )
    ]
    return JsonResponse({"results": results})


@canonical_learner_self_or_staff(kwarg="learner_id")
def pack(request, learner_id):
    if request.method != "GET":
        return _error("Method not allowed.", 405)
    learner_identity = _boundary_identity(request, learner_id)
    start, end, _kind, source = _programme_window(learner_identity)
    if start is None:
        return _error("This learner has no programme start date recorded.", 422)

    review_date = _parse_date_param(request.GET.get("review_date"))
    period = resolve_review_period(
        programme_start=start, programme_end=end, today=date.today(), review_date=review_date,
        programme_id=_curriculum_programme_id(source),
    )
    try:
        pack_data = build_review_pack(learner_identity, period, generated_by=_current_email(request))
    except LearnerIdentityError:
        return _error(f"No learner found with id {learner_id}.", 404)
    return JsonResponse(pack_data)


@canonical_learner_self_or_staff(kwarg="learner_id")
def latest_run(request, learner_id):
    """Does a PPTX already exist for this exact review? Backs a review card's
    "Create slides" vs "Slides"/"View slides" button state, and the same
    check when the modal opens — scoped to one review_date so a learner's
    review 2 card can never show review 1's (or vice versa). Staff may add
    ``include_draft=1`` while reviewing their own Progress Review draft."""
    if request.method != "GET":
        return _error("Method not allowed.", 405)
    review_date = _parse_date_param(request.GET.get("review_date"))
    if review_date is None:
        return _error("review_date is required (YYYY-MM-DD).", 400)

    learner_identity = _boundary_identity(request, learner_id)
    account = authenticate_request(request)
    include_draft = request.GET.get("include_draft") == "1" and account is not None and _is_staff(account)
    row = (runs.get_latest_run_for_period if include_draft else runs.get_latest_completed_run_for_period)(
        learner_identity.profile_id, review_date,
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
@staff_only()
def generate(request, learner_id):
    if request.method != "POST":
        return _error("Method not allowed.", 405)
    payload = _json_body(request)
    if payload is None:
        return _error("Invalid JSON body.", 400)

    review_date = _parse_date_param(payload.get("review_date"))
    try:
        result = _generate_for_learner(
            learner_id, review_date=review_date, generated_by=_current_email(request), save_as_draft=True,
        )
    except GenerationError as exc:
        return _error(exc.message, exc.status)
    return JsonResponse(result, status=201)


@csrf_exempt
@staff_only()
def bulk_generate(request):
    if request.method != "POST":
        return _error("Method not allowed.", 405)
    payload = _json_body(request)
    if payload is None:
        return _error("Invalid JSON body.", 400)

    learner_ids = payload.get("learner_ids")
    if learner_ids:
        try:
            ids = [int(value) for value in learner_ids]
        except (TypeError, ValueError):
            return _error("learner_ids must be a list of integers.", 400)
    else:
        from learner_api.models import LearnerProfile

        ids = list(
            LearnerProfile.objects.filter(lifecycle_status="active")
            .exclude(enrolment_id__isnull=True)
            .values_list("enrolment_id", flat=True)
        )

    review_date = _parse_date_param(payload.get("review_date"))
    generated_by = _current_email(request)
    results = []
    for learner_id in ids:
        try:
            results.append(_generate_for_learner(
                learner_id, review_date=review_date, generated_by=generated_by, save_as_draft=True,
            ))
        except GenerationError as exc:
            results.append({"learnerId": learner_id, "generationStatus": "failed", "error": exc.message})
        except Exception:  # one learner's failure must never sink the batch
            logger.exception("Bulk progress review generation crashed for learner %s", learner_id)
            results.append({"learnerId": learner_id, "generationStatus": "failed", "error": "Unexpected error."})

    return JsonResponse({"results": results})
