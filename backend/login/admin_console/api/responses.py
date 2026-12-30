"""Shared request and response helpers of the console endpoints: errors, JSON bodies, cross-site rejection and paging.

Moved from login/platform_admin.py unchanged.
"""
import json

from django.http import JsonResponse
from login.admin_console.domain.console_rules import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE


def _error(message, status, code=None):
    payload = {"error": message}
    if code:
        payload["code"] = code
    return JsonResponse(payload, status=status)


def _json_dict(value):
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            decoded = json.loads(value)
        except ValueError:
            return {}
        return decoded if isinstance(decoded, dict) else {}
    return {}


def _reject_cross_site(request):
    """Same CSRF stance as ``login.views`` — a custom header no cross-origin
    form post can set. Kept identical so the SPA client speaks one dialect."""
    if request.headers.get("X-Requested-With") != "XMLHttpRequest":
        return _error("Missing X-Requested-With header.", 403, code="csrf")
    return None


def _paging(request):
    """Read ``page``/``pageSize``, clamped. Bad input pages from the top rather
    than 400-ing: a console table should not blank out over a stray query string."""
    try:
        page = max(1, int(request.GET.get("page", 1)))
    except (TypeError, ValueError):
        page = 1
    try:
        size = int(request.GET.get("pageSize", DEFAULT_PAGE_SIZE))
    except (TypeError, ValueError):
        size = DEFAULT_PAGE_SIZE
    size = max(1, min(size, MAX_PAGE_SIZE))
    return page, size
