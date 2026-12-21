"""Parse dates, format ISO values, clean identifiers and detect a curriculum-scope change; no I/O.

Moved from engagement_api/feedback.py unchanged.
"""
from django.utils import timezone
from django.utils.dateparse import parse_datetime


def _dt(value):
    if not value:
        return None
    parsed = parse_datetime(str(value))
    if parsed is None:
        raise ValueError('Dates must be ISO-8601 date/time values.')
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed)
    return parsed


def _iso(value):
    return value.isoformat() if value else None


def _clean(value):
    return str(value or '').strip()


def _same_identifier(left, right):
    return _clean(left).casefold() == _clean(right).casefold()


def _curriculum_scope_changed(form, payload):
    fields = {
        'formType': form.form_type,
        'deliveryScope': form.delivery_scope,
        'programmeId': form.programme_id,
        'cohortId': form.cohort_id,
        'groupId': form.group_id,
        'moduleCatalogueId': form.module_catalogue_id,
    }
    return any(key in payload and not _same_identifier(payload[key], current) for key, current in fields.items())
