"""Read the JSON body and the acting user of a plan request.

Moved from manual_audit_api/plan_views.py unchanged.
"""
import json


def _actor(body):
    return str(body.get("updated_by") or body.get("created_by") or "").strip()[:200] or None


def _body(request):
    try:
        parsed = json.loads(request.body or b"{}")
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None
