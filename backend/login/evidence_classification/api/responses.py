"""Shared error and paging helpers of the evidence endpoints.

Moved from login/admin_evidence.py unchanged.
"""
from django.http import JsonResponse
from login.evidence_classification.domain.classification_rules import (
    DEFAULT_PAGE_SIZE,
    MAX_PAGE_SIZE,
)


def _error(message, status, code=None):
    payload = {"error": message}
    if code:
        payload["code"] = code
    return JsonResponse(payload, status=status)


def _paging(request):
    try:
        page = max(1, int(request.GET.get("page", 1)))
    except (TypeError, ValueError):
        page = 1
    try:
        page_size = int(request.GET.get("pageSize", DEFAULT_PAGE_SIZE))
    except (TypeError, ValueError):
        page_size = DEFAULT_PAGE_SIZE
    return page, max(1, min(page_size, MAX_PAGE_SIZE))
