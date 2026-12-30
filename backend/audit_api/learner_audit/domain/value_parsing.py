"""Turn stored JSON, text and numbers into clean values and warnings; no I/O.

Moved from audit_api/views.py unchanged.
"""
import datetime
import decimal
import json
import re
import uuid


def _json_safe(value):
    if isinstance(value, (datetime.date, datetime.datetime)):
        return value.isoformat()
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, list):
        return [_json_safe(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    return value


def _parse_json_value(value, path, warnings):
    if value in (None, ""):
        return None
    if isinstance(value, (dict, list)):
        return value
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            warnings.append(_warning("invalid_json", f"{path} contains invalid JSON text.", path))
            return None
    warnings.append(_warning("invalid_json_type", f"{path} is not a JSON object, array, or text value.", path))
    return None


def _warning(code, message, path="", severity="warning"):
    return {"code": code, "message": message, "path": path, "severity": severity}


def _text(value):
    if value is None:
        return ""
    if isinstance(value, str):
        return re.sub(r"\s+", " ", value).strip()
    return str(value)


def _number(value):
    if value in (None, ""):
        return None
    if isinstance(value, (int, float, decimal.Decimal)) and not isinstance(value, bool):
        return float(value)
    match = re.search(r"-?\d+(?:\.\d+)?", str(value))
    return float(match.group(0)) if match else None


def _integer(value):
    number = _number(value)
    return int(number) if number is not None else None


def _value_from_keys(row, *keys):
    if not isinstance(row, dict):
        return None
    lowered = {str(key).lower(): key for key in row.keys()}
    for key in keys:
        if key in row:
            return row.get(key)
        original = lowered.get(str(key).lower())
        if original is not None:
            return row.get(original)
    return None


def _round_hours(value):
    return float(decimal.Decimal(str(value)).quantize(decimal.Decimal("0.01")))


def _dedupe_warnings(warnings):
    seen = set()
    result = []
    for warning in warnings:
        key = (warning.get("code"), warning.get("path"), warning.get("message"))
        if key in seen:
            continue
        seen.add(key)
        result.append(warning)
    return result
