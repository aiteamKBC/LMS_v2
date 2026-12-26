"""GET the wizard layout in force and PUT a new version from the builder, with the
response shape and the publishing actor.
"""
import json
import logging

from django.db import DatabaseError, connections, transaction
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from enrolment_api.auth import enrolment_login_required
from enrolment_api.wizard_form.domain.layout_normalization import normalize_layout
from enrolment_api.wizard_form.domain.layout_values import LayoutError, MAX_LAYOUT_BYTES
from enrolment_api.wizard_form.infrastructure.layout_store import (
    CONN,
    LAYOUT_TABLE,
    apply_plan,
    ensure_layout_table,
    read_current,
)

logger = logging.getLogger('enrolment_api.wizard_layout')


def _error(message, status):
    return JsonResponse({"error": message}, status=status)


def _payload(current):
    if current is None:
        return {"layout": None, "version": None, "updatedAt": "", "updatedBy": ""}
    version, layout, created_at, created_by = current
    return {
        "layout": layout,
        "version": version,
        "updatedAt": created_at.isoformat() if created_at else "",
        "updatedBy": created_by or "",
    }


def _actor(request):
    account = getattr(request, "login_account", None)
    if account is not None:
        return getattr(account, "display_name", None) or getattr(account, "email", None) or f"{account.role}:{account.subject_id}"
    user = getattr(request, "user", None)
    if user is not None and getattr(user, "is_authenticated", False):
        return f"django:{user.get_username()}"
    return None


@enrolment_login_required
def wizard_layout(request):
    """The layout in force. Readable by anyone who can open a wizard."""
    if request.method != "GET":
        return _error("Method not allowed.", 405)
    try:
        with connections[CONN].cursor() as cursor:
            return JsonResponse(_payload(read_current(cursor)))
    except DatabaseError as exc:
        logger.warning("Could not read the wizard layout: %s", exc)
        return _error("Could not load the wizard layout.", 502)


@enrolment_login_required
@csrf_exempt
def publish_wizard_layout(request):
    """Publish a new layout. Staff with enrolment access only (see auth.py)."""
    if request.method not in ("PUT", "POST"):
        return _error("Method not allowed.", 405)
    if not request.body:
        return _error("Request body is required.", 400)
    if len(request.body) > MAX_LAYOUT_BYTES:
        return _error("Layout too large.", 413)
    try:
        body = json.loads(request.body)
    except ValueError:
        return _error("Request body must be valid JSON.", 400)
    if not isinstance(body, dict):
        return _error("Request body must be a JSON object.", 400)
    base_version = body.get("baseVersion")
    if base_version is not None and not isinstance(base_version, int):
        return _error("'baseVersion' must be a number or null.", 400)

    try:
        with transaction.atomic(using=CONN):
            with connections[CONN].cursor() as cursor:
                ensure_layout_table(cursor)
                # One publish at a time, so two admins cannot both pass the
                # version check below and the later one silently win.
                cursor.execute(f'LOCK TABLE enrolment."{LAYOUT_TABLE}" IN SHARE ROW EXCLUSIVE MODE')
                current = read_current(cursor)
                current_version = current[0] if current else None
                if current_version != base_version:
                    return _error(
                        "Someone else has published the wizard since you opened it. "
                        "Reload the builder to see their changes, then make yours again.",
                        409,
                    )
                layout, plan = normalize_layout(body.get("layout"), current[1] if current else None)
                apply_plan(cursor, plan)
                cursor.execute(
                    f'INSERT INTO enrolment."{LAYOUT_TABLE}" ("Layout", "Created_by") VALUES (%s::jsonb, %s) '
                    'RETURNING id, "Created_at"',
                    [json.dumps(layout), _actor(request)],
                )
                version, created_at = cursor.fetchone()
    except LayoutError as exc:
        return _error(str(exc), 400)
    except DatabaseError as exc:
        logger.warning("Could not publish the wizard layout: %s", exc)
        return _error(f"Could not publish the wizard layout: {exc}", 502)

    return JsonResponse(_payload((version, layout, created_at, _actor(request))))
