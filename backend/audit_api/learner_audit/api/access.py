"""Audit permission check and the JSON error response the audit endpoints share.

Moved from audit_api/views.py unchanged; views re-exports every name, so urls,
management commands and patches on audit_api.views keep working.
"""
import os

from django.http import JsonResponse


def _error(message, status):
    return JsonResponse({"error": message}, status=status)


def _has_audit_permission(request, write=False):
    if os.environ.get("AUDIT_API_REQUIRE_AUTH", "").lower() not in {"1", "true", "yes"}:
        return True
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return False
    if user.is_staff or user.is_superuser:
        return True
    permission = "audit.export" if write else "audit.view"
    return user.has_perm(permission)
