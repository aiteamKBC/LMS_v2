"""Strict read-only calendar resolution for the Student Weekly projection."""
import json


def normalise_projected_calendar(module):
    """Decode raw-cursor JSON text without relaxing scheduler validation."""
    result = dict(module)
    if 'module_catalogue_id' not in result and result.get('id'):
        result['module_catalogue_id'] = result['id']
    for field in ('weekly_schedule', 'session_holidays', 'session_overrides'):
        value = result.get(field)
        if isinstance(value, str):
            try:
                result[field] = json.loads(value)
            except ValueError:
                # Keep malformed values for the canonical field parser/validator.
                pass
    return result


def prepare_weekly_calendars(modules):
    """Resolve canonical Module identity/settings before a consumer projects them."""
    from curriculum_api.delivery_calendar import read_module_calendar_context
    return read_module_calendar_context([normalise_projected_calendar(row) for row in modules])
