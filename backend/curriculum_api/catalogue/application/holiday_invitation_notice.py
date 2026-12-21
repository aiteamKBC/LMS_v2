"""Holiday invitation notices for a module: the staff gate and the planner read.

The notice rule itself is pure and stays in catalogue.domain.holiday_invitation_notice;
this module adds the session check and the current planner reads it composes.
The root name curriculum_api.holiday_invitation_notice points here.
"""
from curriculum_api.catalogue.domain.holiday_invitation_notice import holiday_invitation_notice

__all__ = ['holiday_invitation_notice', 'module_holiday_invitation_notice', 'staff_notice_allowed']


def staff_notice_allowed(request):
    """Use the real platform session, never a URL parameter or client role hint."""
    from login.sessions import authenticate_request
    from ...teams_endpoint_guard import TEAMS_STAFF_ROLES
    account = authenticate_request(request)
    return account is not None and getattr(account, 'role', None) in TEAMS_STAFF_ROLES


def module_holiday_invitation_notice(module, group, holidays, occurrences, time_zone):
    """Reuse the current planner without changing a module or its sync verdict."""
    from ...catalogue.infrastructure.calendar_runtime import module_delivery_row
    from ...catalogue.infrastructure.session_plan_composition import module_session_plan_for_weeks
    from ...catalogue.domain.delivery_values import module_stored_week_count
    delivery = module_delivery_row(module, group)
    plan = module_session_plan_for_weeks(delivery, module_stored_week_count(module), holidays=holidays)
    return holiday_invitation_notice(occurrences, plan, time_zone)
