"""Publishing and revising a deck: corrected fields, replacement photos, a re-uploaded PPTX, or the owner's own deck."""
import io
import logging

from django.conf import settings
from django.http import HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from login.permissions import staff_only
from progress_reviews_api import edits, mcm, runs, storage
from progress_reviews_api.evidence_images import default_image_fetcher
from progress_reviews_api.identity import LearnerIdentityError, identity_for_run
from progress_reviews_api.permissions import canonical_learner_self_only
from progress_reviews_api.review_decks.api.deck_access import _editable_run, _readable_run
from progress_reviews_api.review_decks.api.request_values import (
    _current_email,
    _error,
    _json_body,
    _parse_date_param,
    _uploaded_pptx,
)
from progress_reviews_api.review_decks.application.deck_generation import (
    _generate_for_learner,
    _new_revision,
    _result_for_run,
)
from progress_reviews_api.review_decks.domain.deck_rules import (
    GenerationError,
    MAX_EDIT_IMAGE_BYTES,
    _image_content_type,
)
from progress_reviews_api.review_decks.infrastructure.upload_files import _normalised_jpeg

logger = logging.getLogger('progress_reviews_api.views')


@csrf_exempt
def publish(request, review_id):
    """Publish a generated draft after its owner has reviewed it."""
    if request.method != "POST":
        return _error("Method not allowed.", 405)
    run, learner_identity, _edited_by, error = _editable_run(request, review_id)
    if error:
        return error
    if run["generation_status"] != "draft":
        return _error("This deck is already saved.", 409)
    if not runs.publish_run(review_id):
        return _error("The draft could not be saved. Please reload and try again.", 409)
    saved = runs.get_run(review_id)
    if not saved:
        return _error("The saved deck could not be found.", 404)
    try:
        return JsonResponse(_result_for_run(saved, learner_identity))
    except LearnerIdentityError:
        return _error("Review learner identity is inconsistent.", 409)


@csrf_exempt
def edit(request, review_id):
    """GET the deck's editable fields; POST {"edits": {...}} to render a
    corrected version (a new run — the version it revises is kept)."""
    if request.method not in ("GET", "POST"):
        return _error("Method not allowed.", 405)
    run, learner_identity, edited_by, error = _editable_run(request, review_id)
    if error:
        return error
    snapshot = runs.get_snapshot(review_id)
    if not snapshot:
        return _error("This deck has no stored data to edit.", 404)
    review_kind = run.get("review_kind") or "progress_review"

    if request.method == "GET":
        return JsonResponse({
            **edits.editable_view(snapshot, review_kind=review_kind),
            "revisionSource": run.get("revision_source") or "generated",
        })

    payload = _json_body(request)
    if payload is None or not isinstance(payload.get("edits"), dict):
        return _error("Send the corrected fields as {\"edits\": {...}}.", 400)
    try:
        pack = edits.apply_edits(
            snapshot, payload["edits"], review_kind=review_kind,
            learner_id=learner_identity.enrolment_id,
        )
    except edits.EditError as exc:
        return _error(str(exc), 400)
    try:
        result = _new_revision(
            run, learner_identity, pack, edited_by=edited_by, revision_source="edited",
        )
    except GenerationError as exc:
        return _error(exc.message, exc.status)
    return JsonResponse(result, status=201)


@csrf_exempt
def edit_image(request, review_id):
    """POST an image for one of the deck's photo frames; returns the reference
    to put in that evidence item's image_ref. GET ?ref= streams a photo the
    editor shows (one of this deck's own, or one uploaded for this learner)."""
    if request.method == "GET":
        run, error = _readable_run(request, review_id)
        if error:
            return error
        try:
            learner_identity = identity_for_run(run)
        except LearnerIdentityError:
            return _error("Review learner identity is inconsistent.", 409)
        ref = request.GET.get("ref") or ""
        snapshot = runs.get_snapshot(review_id) or {}
        own = {
            item.get("image_or_screenshot_link")
            for key in ("evidence", "assignments", "workplace_activities")
            for item in snapshot.get(key) or []
        }
        blob = edits.parse_blob_image_ref(ref)
        if not blob or (
            ref not in own
            and not blob[1].startswith(edits.upload_prefix(learner_identity.enrolment_id))
        ):
            return _error("Image not found.", 404)
        data = default_image_fetcher(ref)
        if data is None:
            return _error("Image not found.", 404)
        response = HttpResponse(data, content_type=_image_content_type(data))
        response["Cache-Control"] = "private, max-age=300"
        return response

    if request.method != "POST":
        return _error("Method not allowed.", 405)
    run, learner_identity, _edited_by, error = _editable_run(request, review_id)
    if error:
        return error
    upload = request.FILES.get("image")
    if upload is None:
        return _error("Choose an image to upload.", 400)
    if upload.size > MAX_EDIT_IMAGE_BYTES:
        return _error("Images must be 10 MB or smaller.", 400)
    jpeg = _normalised_jpeg(upload.read())
    if jpeg is None:
        return _error("Upload a JPEG, PNG or WebP image.", 400)
    blob_name = (
        f"{edits.upload_prefix(learner_identity.enrolment_id)}{runs.new_run_id()}.jpg"
    )
    try:
        storage.upload_image(io.BytesIO(jpeg), blob_name)
    except Exception:
        logger.exception("Could not store an edit image for run %s", review_id)
        return _error("The image could not be stored.", 502)
    return JsonResponse({"imageRef": edits.blob_image_ref(settings.AZURE_PROGRESS_REVIEW_CONTAINER, blob_name)}, status=201)


@csrf_exempt
def upload_revision(request, review_id):
    """POST a .pptx the owner edited in PowerPoint; it becomes the deck's newest
    version (a new run — the version it revises is kept)."""
    if request.method != "POST":
        return _error("Method not allowed.", 405)
    run, learner_identity, edited_by, error = _editable_run(request, review_id)
    if error:
        return error
    data, error = _uploaded_pptx(request)
    if error:
        return error
    snapshot = runs.get_snapshot(review_id)
    if not snapshot:
        return _error("This deck has no stored data to revise.", 404)
    try:
        result = _new_revision(
            run, learner_identity, snapshot, edited_by=edited_by,
            revision_source="uploaded", pptx_bytes=data,
        )
    except GenerationError as exc:
        return _error(exc.message, exc.status)
    return JsonResponse(result, status=201)


def _upload_own(request, learner_id, *, date_field, review_kind, save_as_draft=True):
    if request.method != "POST":
        return _error("Method not allowed.", 405)
    data, error = _uploaded_pptx(request)
    if error:
        return error
    meeting_date = _parse_date_param(request.POST.get(date_field))
    if meeting_date is None:
        return _error(f"{date_field} is required (YYYY-MM-DD).", 400)
    try:
        result = _generate_for_learner(
            learner_id, review_date=meeting_date, generated_by=_current_email(request),
            review_kind=review_kind, uploaded_pptx=data, save_as_draft=save_as_draft,
        )
    except GenerationError as exc:
        return _error(exc.message, exc.status)
    return JsonResponse(result, status=201)


@csrf_exempt
@staff_only()
def upload_own(request, learner_id):
    """POST multipart {file, review_date}: the coach's own Progress Review deck
    instead of a generated one."""
    return _upload_own(request, learner_id, date_field="review_date", review_kind="progress_review", save_as_draft=True)


@csrf_exempt
@canonical_learner_self_only(kwarg="learner_id")
def mcm_upload_own(request, learner_id):
    """POST multipart {file, meeting_date}: the learner's own MCM deck instead
    of a generated one."""
    return _upload_own(request, learner_id, date_field="meeting_date", review_kind=mcm.REVIEW_KIND, save_as_draft=True)
