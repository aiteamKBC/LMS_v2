"""Allowed quiz statuses and assessment types, and their cleaners; no I/O.

Moved from quiz_api/views.py unchanged.
"""

QUIZ_STATUSES = {"draft", "published", "pending", "validating", "trash", "private"}
ASSESSMENT_TYPES = {"quiz", "checkpoint"}


def _clean_assessment_type(value, default="quiz"):
    assessment_type = str(value or default).strip().lower()
    return assessment_type if assessment_type in ASSESSMENT_TYPES else default


def _clean_quiz_status(value, default="draft"):
    status = str(value or default).strip().lower()
    return status if status in QUIZ_STATUSES else default
