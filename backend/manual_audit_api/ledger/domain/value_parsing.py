"""Parse JSON lists, integers, hours and string lists; no I/O.

Moved from manual_audit_api/ledger_views.py unchanged.
"""
import json


def _json_list(value):
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError):
            return []
        return parsed if isinstance(parsed, list) else []
    return []


def _as_int(value, *, default=None, minimum=None, maximum=None):
    if value in (None, ""):
        return default
    parsed = int(value)
    if minimum is not None and parsed < minimum:
        raise ValueError(f"value must be at least {minimum}")
    if maximum is not None and parsed > maximum:
        raise ValueError(f"value must be at most {maximum}")
    return parsed


def _hours(seconds):
    if seconds is None:
        return None
    return round(float(seconds) / 3600, 2)


def _string_list(value):
    if isinstance(value, list):
        return [str(item) for item in value if item not in (None, "")]
    if value in (None, ""):
        return []
    return [str(value)]
