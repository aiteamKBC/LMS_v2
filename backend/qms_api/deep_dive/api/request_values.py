"""Request helpers shared by the Deep Dive endpoints."""
import json

from qms_api.deep_dive.domain.record_fields import _text


def _actor(request):
    account = getattr(request, "login_account", None)
    return _text(getattr(account, "display_name", None) or getattr(account, "email", None), 255) or "quality-staff"


def _body(request):
    try:
        value = json.loads(request.body or b"{}")
    except (TypeError, ValueError):
        raise ValueError("The request body must be valid JSON.") from None
    if not isinstance(value, dict):
        raise ValueError("The request body must be an object.")
    return value
