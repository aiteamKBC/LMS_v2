"""HTTP adapters for the existing daily and monthly attendance read contracts."""
from datetime import date

from django.db import DatabaseError
from django.http import JsonResponse
from django.views.decorators.http import require_GET

from curriculum_api.attendance.application import live_register_queries as queries
from curriculum_api.attendance.domain.live_register import AmbiguousModuleSessions
from curriculum_api.attendance.infrastructure import live_register_reads as reader


def _parse_request(request):
    try:
        session_date = date.fromisoformat(str(request.GET.get("date") or "").strip())
    except ValueError as exc:
        raise ValueError("Choose a valid attendance date.") from exc
    module_catalogue_id = str(request.GET.get("module_catalogue_id") or "").strip()
    if len(module_catalogue_id) > 128:
        raise ValueError("The selected module is invalid.")
    return session_date, module_catalogue_id


def _parse_month_request(request):
    value = str(request.GET.get("month") or "").strip()
    if len(value) != 7 or value[4] != "-":
        raise ValueError("Choose a valid attendance month.")
    try:
        first = date.fromisoformat(f"{value}-01")
        following = date(first.year + (first.month == 12), first.month % 12 + 1, 1)
    except ValueError as exc:
        raise ValueError("Choose a valid attendance month.") from exc
    module_catalogue_id = str(request.GET.get("module_catalogue_id") or "").strip()
    group_id = str(request.GET.get("group_id") or "").strip()
    module_catalogue_ids = [
        item.strip()
        for item in str(request.GET.get("module_catalogue_ids") or "").split(",")
        if item.strip()
    ]
    if (
        len(module_catalogue_id) > 128
        or len(group_id) > 128
        or len(module_catalogue_ids) > 200
        or any(len(item) > 128 for item in module_catalogue_ids)
        or not (module_catalogue_id or group_id or module_catalogue_ids)
    ):
        raise ValueError("Choose one curriculum module or group for monthly attendance.")
    return first, following, module_catalogue_id, group_id, module_catalogue_ids


@require_GET
def bulk_attendance_live_day_records(request):
    try:
        return JsonResponse(queries.day_records(*_parse_request(request), reader=reader))
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    except DatabaseError:
        return JsonResponse({
            "error": "The live-session attendance register is unavailable. Please try again."
        }, status=503)


@require_GET
def bulk_attendance_live_month_records(request):
    """Read a module or group's scheduled occurrences and saved outcomes for a local month."""
    try:
        return JsonResponse(queries.month_records(*_parse_month_request(request), reader=reader))
    except AmbiguousModuleSessions as exc:
        return JsonResponse({"error": str(exc)}, status=409)
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    except DatabaseError:
        return JsonResponse({"error": "Monthly live-session attendance is unavailable. Please try again."}, status=503)
