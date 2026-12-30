"""Coach input validation errors and the YYYY-MM month rule.

No HTTP here: coach_api.shared.api.validation re-exports both names and turns
ValidationError into a response.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta


class ValidationError(ValueError):
    def __init__(self, fields: dict[str, list[str]]):
        super().__init__("Coach request validation failed")
        self.fields = fields


def validate_month(value: str | None) -> tuple[date, date, str, str]:
    if not value or not isinstance(value, str):
        raise ValidationError({"month": ["Month is required in YYYY-MM format."]})
    if not re.fullmatch(r"\d{4}-\d{2}", value):
        raise ValidationError({"month": ["Must be a valid month in YYYY-MM format."]})
    try:
        start = datetime.strptime(value, "%Y-%m").date().replace(day=1)
    except ValueError as exc:
        raise ValidationError({"month": ["Must be a valid month in YYYY-MM format."]}) from exc
    next_month = date(start.year + (1 if start.month == 12 else 0), 1 if start.month == 12 else start.month + 1, 1)
    end = next_month - timedelta(days=1)
    return start, end, start.strftime("%B %Y"), start.strftime("%Y-%m")
