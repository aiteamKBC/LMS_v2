"""Agreed actions and line-manager questions for the next action period."""

from __future__ import annotations

from progress_reviews_api.pack_assembly.domain.pack_values import NOT_AVAILABLE
from progress_reviews_api.period import ReviewPeriod


def _build_actions(period: ReviewPeriod, progress: dict, otj: dict, priority_ksbs: list) -> list:
    actions = [
        {
            "title": "Close evidence admin",
            "detail": "Review pending uploads and confirm naming/mapping to the right plan areas.",
            "owner": "Coach and learner",
            "due_by": period.action_period_start.isoformat(),
        },
        {
            "title": "Agree next learning focus",
            "detail": f"Confirm progress on {progress.get('next_module', NOT_AVAILABLE)} for the coming action period.",
            "owner": "Learner",
            "due_by": period.action_period_end.isoformat(),
        },
        {
            "title": "Protect off-the-job time",
            "detail": f"Current OTJ status: {otj.get('risk_status', NOT_AVAILABLE)}. Confirm a realistic weekly routine.",
            "owner": "Learner and manager",
            "due_by": period.action_period_end.isoformat(),
        },
    ]
    if priority_ksbs:
        actions.append({
            "title": "Agree a workplace evidence project",
            "detail": f"Target KSBs: {', '.join(item['code'] for item in priority_ksbs[:4])}.",
            "owner": "Learner and manager",
            "due_by": period.action_period_end.isoformat(),
        })
    return actions


def _build_manager_questions(manager_name: str) -> list:
    target = manager_name if manager_name and manager_name != NOT_AVAILABLE else "the line manager"
    return [
        "What improvements have you seen in confidence, independence, or professional judgement?",
        "Which workplace examples best show applied learning rather than routine activity?",
        "Which upcoming project can create strong evidence for the priority KSBs?",
        "What evidence can you verify for portfolio and EPA readiness?",
        "Are there any concerns, barriers, or support needs to address before the next review?",
    ], target
