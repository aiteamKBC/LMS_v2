"""Request helpers shared by the deck endpoints."""
import json
from datetime import datetime

from django.http import JsonResponse
from progress_reviews_api.review_decks.domain.deck_rules import MAX_UPLOADED_PPTX_BYTES
from progress_reviews_api.review_decks.infrastructure.upload_files import _is_pptx


def _error(message, status):
    return JsonResponse({"error": message}, status=status)


def _json_body(request):
    if not request.body:
        return {}
    try:
        payload = json.loads(request.body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def _parse_date_param(value):
    if not value:
        return None
    try:
        return datetime.strptime(str(value), "%Y-%m-%d").date()
    except ValueError:
        return None


def _current_email(request):
    account = getattr(request, "login_account", None)
    return (getattr(account, "email", "") or "").strip() or "system"


def _meeting_date(request):
    return _parse_date_param(request.GET.get("meeting_date"))


def _uploaded_pptx(request):
    """(bytes, None) for a valid uploaded .pptx in request.FILES["file"], else (None, error)."""
    upload = request.FILES.get("file")
    if upload is None:
        return None, _error("Choose a .pptx file to upload.", 400)
    if upload.size > MAX_UPLOADED_PPTX_BYTES:
        return None, _error("The presentation must be 50 MB or smaller.", 400)
    data = upload.read()
    if not _is_pptx(data):
        return None, _error("That file is not a PowerPoint (.pptx) presentation.", 400)
    return data, None
