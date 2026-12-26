"""AI marking endpoints: the prompt a draft would use, and the draft itself."""
import json

from coach_api.ai_feedback.api.submission_scope import _error, _load_scoped_submission
from coach_api.ai_feedback.application.feedback_drafts import (
    _prompt_for,
    extract_prompt_file,
    generate_marking_feedback,
    generate_monthly_feedback,
)
from coach_api.ai_feedback.domain.draft_values import MAX_PROMPT_CHARS, _is_assignment, _s
from coach_api.ai_feedback.infrastructure.policy_files import load_prompt_document
from coach_api.shared.api.auth import coach_access_required, read_only_view
from django.conf import settings
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST


@coach_access_required
@read_only_view
def coach_marking_ai_prompt(request, submission_id):
    """GET /coach_api/coach/marking-queue/<id>/ai-prompt

    The marking policy this submission would be assessed under, so the coach can
    read it and edit it before generating. Which of the two applies is resolved
    here rather than in the client, from the same list the generator uses.

    The *authored document* is returned, not the assembled system message: the
    latter has the learner's evidence, KSB list and EPA plan interpolated into
    it, and handing that back for editing would let a stale copy of the evidence
    be sent as policy. The evidence always travels separately, in the user
    message, so an edited prompt is still marked against this learner's work.
    """
    submission, error = _load_scoped_submission(request, submission_id)
    if error is not None:
        return error

    return marking_prompt_response(submission)


def marking_prompt_response(submission):
    """The saved instructions for a submission already authorized by its reader."""
    document, filename, kind = _prompt_for(submission)
    # A missing or unreadable file is reported rather than refused: the coach can
    # still write a prompt of their own and generate with it, which is more use
    # than an error that blocks the panel entirely. ``available`` tells the page
    # which of those two situations it is in.
    available = bool(document.strip())
    return JsonResponse({
        "kind": kind,
        "prompt": document if available else "",
        "file": filename,
        "available": available,
        "maxChars": MAX_PROMPT_CHARS,
    })


@csrf_exempt
@require_POST
@coach_access_required
@read_only_view
def coach_marking_ai_feedback(request, submission_id):
    """POST /coach_api/coach/marking-queue/<id>/ai-feedback

    Returns a draft only. Nothing about the submission is modified: the coach
    edits the text and then presses one of the existing decision buttons, which
    is the only path that writes.

    POST rather than GET because the submission text and KSB framework are far
    too large to pass as query parameters, and because it costs a model call --
    not because it mutates. ``read_only_view`` records that, so a super-admin
    reading a coach's workspace can generate a draft without the view-as guard
    refusing it as a write; there is nothing here for that guard to protect.
    """
    from django.db.models.functions import Lower, Trim

    from learner_api.models import LearnerProfile

    from coach_api.marking.infrastructure.queue_sql import MARKING_QUEUE_COLUMNS
    from coach_api.shared.domain.values import normalize_email
    from coach_api.marking.application.serializers import serialize_marking_submission

    if not settings.OPENAI_API_KEY:
        return _error(
            "AI marking is not configured on this server.", 503, "openai_not_configured",
        )

    submission, error = _load_scoped_submission(request, submission_id)
    if error is not None:
        return error

    return marking_feedback_response(request, submission)


def marking_feedback_response(request, submission):
    """Generate a draft from an authorized snapshot without saving a decision."""
    if not settings.OPENAI_API_KEY:
        return _error(
            "AI marking is not configured on this server.", 503, "openai_not_configured",
        )

    # An optional prompt in the body replaces the authored policy for this call
    # only. Nothing is written to the .MD files: an edit there would silently
    # change marking for every coach on the platform, which is a curriculum
    # decision rather than something one review should be able to do.
    # The body is optional: the button posts nothing at all when the coach has
    # not edited the prompt, so a missing or blank body means "use the authored
    # file" rather than a malformed request.
    uploaded_prompt_name = ""
    uploaded_prompt = ""
    if request.content_type and request.content_type.startswith("multipart/form-data"):
        payload = {"prompt": request.POST.get("prompt", ""), "activities": request.POST.get("activities")}
        prompt_file = request.FILES.get("promptFile")
        if prompt_file is not None:
            try:
                uploaded_prompt_name, uploaded_prompt = extract_prompt_file(prompt_file)
            except ValueError as exc:
                return _error(str(exc), 400, "invalid_prompt_file")
    else:
        body = (request.body or b"").strip()
        if body:
            try:
                payload = json.loads(body)
            except (TypeError, ValueError, UnicodeDecodeError):
                return _error("The request body was not valid JSON.", 400, "invalid_json")
        else:
            payload = {}
    prompt = _s(payload.get("prompt")) if isinstance(payload, dict) else ""
    if len(prompt) > MAX_PROMPT_CHARS:
        return _error(
            f"The prompt is too long ({len(prompt):,} characters). "
            f"The limit is {MAX_PROMPT_CHARS:,}.",
            400,
            "prompt_too_long",
        )
    # Empty means "use the authored file", so a cleared box cannot accidentally
    # send an empty policy to the model. A file is additive: the authored policy
    # (or the coach's edited policy) remains the base, while the uploaded guide
    # supplies the assessment-specific criteria for this draft.
    if uploaded_prompt:
        base_prompt = prompt or load_prompt_document()
        prompt = (
            f"{base_prompt}\n\n"
            f"Additional marking guidance supplied by the coach ({uploaded_prompt_name}):\n"
            f"{uploaded_prompt}"
        )
        if len(prompt) > MAX_PROMPT_CHARS:
            return _error(
                f"The combined marking guidance is too long. The limit is {MAX_PROMPT_CHARS:,} characters.",
                400,
                "prompt_too_long",
            )
    prompt = prompt or None

    # Which policy applies depends on what is being marked -- resolved by
    # _is_assignment, from the same list the prompt endpoint uses, so the text
    # the coach was shown is the text that marks their submission.
    from coach_api.ai_reflection import generate_reflection_feedback
    from coach_api.marking_parts import parse_activities

    try:
        if submission.get("monthlySections"):
            # A monthly report is drafted in two sections: the assignment
            # (steps 2-4) first, then the reflection and monthly activities
            # (steps 5-8) written with that assignment feedback in view.
            text, meta = generate_monthly_feedback(
                submission, prompt=prompt,
                activities=parse_activities(payload.get("activities") if isinstance(payload, dict) else None),
            )
        elif _is_assignment(submission):
            text, meta = generate_marking_feedback(submission, prompt=prompt)
        else:
            text, meta = generate_reflection_feedback(submission, prompt=prompt)
    except RuntimeError as exc:
        return _error(str(exc), 502, "ai_generation_failed")

    if uploaded_prompt_name:
        meta["promptFile"] = uploaded_prompt_name
        meta["promptSource"] = "custom-file"
    return JsonResponse({"feedback": text, "meta": meta})
