"""Per-request support id, shared by coach error responses and diagnostics."""

from __future__ import annotations

import uuid


def request_id_for(request) -> str:
    request_id = str(getattr(request, "request_id", "") or "").strip()
    if not request_id:
        request_id = str(uuid.uuid4())
        request.request_id = request_id
    return request_id
