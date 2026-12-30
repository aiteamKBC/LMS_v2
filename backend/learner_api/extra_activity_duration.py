"""Exact imported durations, with unchanged whole-minute native entry rules."""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, str, Decimal)):
        raise ValueError('Enter a valid activity duration.')
    try:
        result = Decimal(value)
    except (InvalidOperation, ValueError):
        raise ValueError('Enter a valid activity duration.') from None
    if not result.is_finite():
        raise ValueError('Enter a valid activity duration.')
    return result


def source_minutes(activity):
    """Only a preserved source submission can justify a historical fraction."""
    source = activity.get('reflection_payload') or {}
    reference = activity.get('source_reflection_id')
    if not isinstance(source, dict) or not reference or str(source.get('id')) != str(reference):
        return None
    try:
        minutes = _number(source.get('actual_time_hours')) * 60
        requested = _number(activity.get('requested_minutes'))
    except ValueError:
        return None
    return minutes if minutes > 0 and minutes == requested else None


def approval_minutes(activity, value):
    """Allow a full exact historical approval; partial approvals stay integral."""
    if isinstance(value, bool) or not isinstance(value, (int, Decimal)):
        raise ValueError('Approved minutes must be a whole number within the submitted duration.')
    minutes = _number(value)
    requested = _number(activity.get('requested_minutes'))
    if not 1 <= minutes <= requested:
        raise ValueError('Approved minutes must be within the submitted duration.')
    if minutes != minutes.to_integral_value():
        if source_minutes(activity) != minutes:
            raise ValueError('Approved minutes must be a whole number within the submitted duration.')
        return minutes
    return int(minutes)


def approved_seconds(activity):
    # The ledger stores whole seconds, as does the existing reflection trigger.
    # Keep the full original decimal hours/minutes in the activity and receipt.
    minutes = approval_minutes(activity, activity.get('approved_minutes'))
    return int((Decimal(minutes) * 60).quantize(Decimal('1'), rounding=ROUND_HALF_UP))
