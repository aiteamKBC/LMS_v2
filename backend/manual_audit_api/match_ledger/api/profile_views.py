"""Health and learner profile endpoints.

Moved from manual_audit_api/match_ledger_views.py unchanged.
"""
from audit_api.learner_exclusions import is_excluded_learner

from django.db import DatabaseError, connections
from django.http import HttpRequest, JsonResponse
from django.views.decorators.http import require_GET
from manual_audit_api.common import CONN
from manual_audit_api.match_ledger.domain.value_parsing import (
    _learner_id,
    _training_plan_from_audit,
)
from manual_audit_api.match_ledger.infrastructure.profile_dates_store import (
    _apply_profile_date_overrides,
)
from manual_audit_api.match_ledger.infrastructure.profile_sources import (
    _load_profile_learner,
    _load_profile_sources,
)


@require_GET
def health(_request: HttpRequest) -> JsonResponse:
    alias = CONN if CONN in connections.databases else "default"
    with connections[alias].cursor() as cursor:
        cursor.execute("SELECT current_database(), now()")
        database, timestamp = cursor.fetchone()
    return JsonResponse({"ok": True, "source": "Manual_audit", "database": database, "time": timestamp})


@require_GET
def learner_profile(request: HttpRequest) -> JsonResponse:
    """Return the rich cross-source profile for any Manual_audit learner."""
    learner_key = request.GET.get("learner", "").strip().lower()
    if not learner_key or len(learner_key) > 200:
        return JsonResponse({"error": "A valid learner is required."}, status=400)
    if is_excluded_learner(learner_key, learner_key):
        return JsonResponse({"error": "Learner not found."}, status=404)

    try:
        learner = _load_profile_learner(learner_key)
    except (KeyError, DatabaseError) as error:
        return JsonResponse(
            {"error": "Could not read the learner from Manual_audit.", "details": str(error)},
            status=503,
        )
    if learner is None:
        return JsonResponse({"error": "Learner not found."}, status=404)

    try:
        sources = _load_profile_sources(
            learner["aptem_id"],
            learner.get("email"),
            learner.get("name"),
        )
    except DatabaseError as error:
        return JsonResponse(
            {"error": "Could not load the learner profile sources.", "details": str(error)},
            status=503,
        )

    # Auditor-corrected dates replace the source values everywhere the profile
    # is consumed (journal header, profile page, PDF).
    try:
        with connections[CONN].cursor() as cur:
            _apply_profile_date_overrides(cur, learner["aptem_id"], sources["learning_delivery"])
    except (KeyError, DatabaseError):
        pass  # missing override table must never block the profile itself

    training_plan = _training_plan_from_audit(learner.get("training_plan"))

    return JsonResponse({
        "id": _learner_id(learner["name"]),
        "aptem_id": str(learner["aptem_id"]),
        "name": learner["name"],
        "email": learner.get("email"),
        "programme": learner.get("programme_name") or "Unknown programme",
        "programme_status": (
            sources["programme_status"]
            if sources["programme_status"] not in (None, "", "Unknown")
            else learner.get("programme_status") or "Unknown"
        ),
        "break_in_learning": sources["break_in_learning"],
        "coach": learner.get("coach") or {"name": None, "email": None},
        "planned_hours": sources["learning_delivery"].get("planned_hours"),
        "learning_delivery": sources["learning_delivery"],
        "contracts": sources["contracts"],
        "training_plan": training_plan,
        "skills_radar": sources["skills_radar"],
        "certifications": sources["certifications"],
        "employment": sources["employment"],
        "programme_understanding": sources["programme_understanding"],
    })
