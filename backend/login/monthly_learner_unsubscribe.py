"""Public, same-origin proxy for monthly learner resource unsubscribes.

The emailed token is the only credential. This endpoint does not read or write
LMS data; n8n owns token validation and the unsubscribe record.
"""

import json
import re

import httpx
from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST


WEBHOOK_URL = "https://n8n.srv943390.hstgr.cloud/webhook/kbc-monthly-learner-unsubscribe"
TOKEN_PATTERN = re.compile(r"[0-9a-f]{64}\Z")


def _result(state, status):
    response = JsonResponse({"status": state}, status=status)
    response["Referrer-Policy"] = "no-referrer"
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response


@csrf_exempt
@require_POST
@never_cache
def confirm(request):
    # JSON and this custom header require a browser preflight from other origins;
    # a cross-site HTML form cannot submit a token to this public endpoint.
    if request.content_type != "application/json" or request.headers.get("X-Requested-With") != "XMLHttpRequest":
        return _result("error", 403)
    if len(request.body) > 1024:
        return _result("invalid", 400)
    try:
        payload = json.loads(request.body)
    except (ValueError, UnicodeDecodeError):
        return _result("invalid", 400)
    token = payload.get("token") if isinstance(payload, dict) else None
    if not isinstance(token, str) or not TOKEN_PATTERN.fullmatch(token):
        return _result("invalid", 400)

    try:
        upstream = httpx.post(WEBHOOK_URL, json={"token": token}, timeout=10.0, follow_redirects=False)
    except httpx.RequestError:
        return _result("error", 502)

    # The supplied n8n workflow returns HTML: 200 for a saved unsubscribe and
    # 400 for an invalid token. Never present other responses as success.
    if upstream.status_code == 200:
        return _result("success", 200)
    if upstream.status_code == 400:
        return _result("invalid", 400)
    return _result("error", 502)
