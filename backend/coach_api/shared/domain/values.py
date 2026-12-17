"""Coach value normalisation shared by every coach feature: numbers, text, emails and loose row/contact lookups. Pure: no Django, SQL, HTTP or provider access."""

from decimal import Decimal
from decimal import InvalidOperation
import json
import re


def to_decimal(value) -> Decimal:
    if value in (None, ""):
        return Decimal("0")
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return Decimal("0")


def to_int(value) -> int:
    return int(to_decimal(value))


def to_number(value) -> float:
    return float(to_decimal(value))


def percentage(numerator, denominator) -> int:
    denominator_value = to_decimal(denominator)
    if denominator_value <= 0:
        return 0
    numerator_value = to_decimal(numerator)
    value = int(round((numerator_value / denominator_value) * 100))
    return max(0, min(100, value))


def parse_variance(value: str | None) -> int:
    if not value:
        return 0
    match = re.search(r"-?\d+", value)
    return int(match.group()) if match else 0


def build_initials(full_name: str | None) -> str:
    if not full_name:
        return "?"
    parts = [part for part in full_name.split() if part]
    if not parts:
        return "?"
    if len(parts) == 1:
        return parts[0][:2].upper()
    return f"{parts[0][0]}{parts[-1][0]}".upper()


def normalize_email(value: str | None) -> str:
    return (value or "").strip().lower()


def normalize_person_name(value: str | None) -> str:
    return " ".join(clean_text(value).lower().split())


def clean_text(value) -> str:
    return "" if value in (None, "") else str(value).strip()


EMAIL_ADDRESS_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def clean_email(value) -> str:
    email = normalize_email(clean_text(value))
    return email if email and EMAIL_ADDRESS_RE.match(email) else ""


def row_value(row, *keys: str):
    if row is None:
        return None
    if isinstance(row, dict):
        lowered = {str(key).casefold(): value for key, value in row.items()}
        for key in keys:
            for candidate in {
                key,
                key.replace("_", " "),
                key.replace("_", ""),
                key.replace(" ", "_"),
            }:
                if candidate in row:
                    return row[candidate]
                lowered_value = lowered.get(candidate.casefold())
                if lowered_value is not None:
                    return lowered_value
        return None
    for key in keys:
        attr = key.replace(" ", "_").replace("-", "_")
        if hasattr(row, attr):
            return getattr(row, attr)
    return None


def iter_contact_dicts(value):
    if isinstance(value, dict):
        lowered_keys = {str(key).casefold() for key in value.keys()}
        if lowered_keys & {
            "email",
            "contactemail",
            "contact_email",
            "contact email",
            "linemanageremail",
            "line_manager_email",
            "line manager email",
        }:
            yield value
        for child in value.values():
            yield from iter_contact_dicts(child)
    elif isinstance(value, list):
        for child in value:
            yield from iter_contact_dicts(child)


def contact_value(contact: dict, *keys: str):
    lowered = {str(key).casefold(): value for key, value in contact.items()}
    for key in keys:
        for candidate in {
            key,
            key.replace("_", " "),
            key.replace("_", ""),
            key.replace(" ", "_"),
        }:
            if candidate in contact:
                return contact[candidate]
            lowered_value = lowered.get(candidate.casefold())
            if lowered_value is not None:
                return lowered_value
    return None


def list_or_empty(value) -> list:
    return value if isinstance(value, list) else []


def is_truthy_value(value) -> bool:
    text = clean_text(value).lower()
    return text in {"1", "true", "yes", "y", "completed", "complete", "done"}


def parse_jsonish(value, fallback):
    if value in (None, ""):
        return fallback
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return fallback
