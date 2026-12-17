"""Compatibility exports for the relocated Dashboard service."""

from coach_api.services.dashboard.context import CoachDashboardContext
from coach_api.services.dashboard.service import CoachDashboardService, dashboard_marking_projection

__all__ = [
    "CoachDashboardContext",
    "CoachDashboardService",
    "dashboard_marking_projection",
]
