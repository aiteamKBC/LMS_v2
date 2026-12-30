"""Safe, stable public errors for Coach API endpoints."""

from __future__ import annotations

from django.http import JsonResponse

from coach_api.shared.infrastructure.request_ids import request_id_for

__all__ = [
    "request_id_for",
    "coach_error",
]


def coach_error(request, *, code: str, message: str, status: int) -> JsonResponse:
    """Return public copy without exception, SQL, Graph, or infrastructure text."""
    return JsonResponse(
        {
            "error": code,
            "message": message,
            "request_id": request_id_for(request),
        },
        status=status,
    )

