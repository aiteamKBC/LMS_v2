"""Small HTTP helpers of the caseload pages."""

from coach_api.shared.domain.values import clean_text
from django.http import JsonResponse


def request_prefers_live_caseload_snapshots(request) -> bool:
    """Opt into expensive live KSB/OTJ recalculation when explicitly requested.

    The dashboard and coach list views only need the persisted caseload
    snapshot, so they stay fast by default. Drill-down callers can pass
    `?live=1` when they genuinely need a fresh recomputation.
    """
    return clean_text(request.GET.get("live")).casefold() in {"1", "true", "yes", "on"}


def _case_file_learner_not_found():
    # Keep ownership failures indistinguishable from an unknown id.
    return JsonResponse({"detail": "Learner not found."}, status=404)
