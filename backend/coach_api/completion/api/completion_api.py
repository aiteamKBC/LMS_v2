"""Authenticated Completion boundary while its persistence is unavailable."""

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods

from learner_api.constants import ACCESS_COACH
from login.identity import accesses_for_staff
from login.permissions import require_access

from coach_api.recordings.api.recordings_api import _staff


def response(data, status=200):
    result = JsonResponse(data, status=status)
    result["Cache-Control"] = "private, no-store"
    return result


def unavailable_payload():
    return {
        "items": [],
        "available": False,
        "reason": "completion_persistence_unavailable",
        "message": (
            "Completion reminders are temporarily unavailable while storage "
            "is being replaced."
        ),
    }


@require_http_methods(["GET", "POST"])
@require_access(ACCESS_COACH)
@csrf_protect
def completion_notifications(request):
    staff = _staff(request.login_account)
    if not staff or ACCESS_COACH not in accesses_for_staff(staff):
        return response({"error": "Coach access is required."}, 403)
    if request.GET.get("viewAsCoach") or request.GET.get("view_as_coach"):
        return response(
            {"error": "Completion notifications belong to the signed-in coach."},
            403,
        )
    if request.method == "POST":
        return response(unavailable_payload(), 409)
    return response(unavailable_payload())
