"""Learner-specific planned hours for materials imported from the old LMS.

An undated imported module with no stored plan uses six hours per authored
session. Other imported targets use authored weeks times the learner's weekly
hours. Never write these projections back to shared modules or actual time.
"""
from datetime import date
from decimal import Decimal
from math import isfinite
import re

from .subject_dates import as_date


def planned_hours(subject_id, module, owner):
    hours = module.get('total_otjh')
    if not is_imported_module(subject_id, module):
        return hours
    authored = module.get('authored_total_otjh', hours)
    if not module.get('start_date') and not module.get('end_date') and _missing_hours(authored):
        sessions = _whole_count(module.get('sessions_number'))
        return None if sessions is None else sessions * 6
    start = as_date((owner or {}).get('start_date'))
    if start is None:
        return hours
    programme = str((owner or {}).get('programme') or '').casefold()
    if start < date(2026, 2, 1):
        weekly_hours = 6
    elif re.search(r'\bpcp\b|\bproject controls? professional\b', programme):
        weekly_hours = 9
    elif re.search(r'\bmarketing\b', programme):
        weekly_hours = 8
    else:
        # No post-cutoff coefficient has been specified for other programmes.
        return hours
    weeks = _whole_count(module.get('weeks_number'))
    return None if weeks is None else weeks * weekly_hours


def _missing_hours(value):
    if value is None or value == '':
        return True
    if isinstance(value, bool):
        return False
    try:
        return float(value) == 0
    except (TypeError, ValueError, OverflowError):
        return False


def _whole_count(value):
    if isinstance(value, bool):
        return None
    try:
        count = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return int(count) if isfinite(count) and count >= 0 and count.is_integer() else None


def is_imported_module(subject_id, module):
    return subject_id.startswith('legacy:') or module.get('source_type') == 'mba-legacy'


def project_modules(modules, owner, links=None):
    """Keep learner-specific targets consistent in every module read surface."""
    imported = {link['id']: ref for ref, link in (links or {}).items()
                if ref.startswith('legacy:') and link.get('id')}
    # Keep the authored value when projecting an already-projected module.
    # Catalogue reads may also carry a separate component-hours total.
    projected = []
    for module in modules:
        ref = imported.get(module['id'], '')
        result = {**module}
        authored = result.pop('authored_total_otjh', module.get('total_otjh'))
        if is_imported_module(ref, module):
            result['authored_total_otjh'] = authored
        result['total_otjh'] = planned_hours(ref, module, owner)
        projected.append(result)
    return projected


def total_hours(values):
    """An unknown module target must not become a partial plan total."""
    values = list(values)
    if any(value is None for value in values):
        return None
    # Decimal and float cannot be added directly.  Convert only the mixed
    # case through the decimal string representation, so homogeneous callers
    # retain their existing return type while API callers still receive a
    # JSON-number-compatible float when any input was a float.
    if (any(isinstance(value, Decimal) for value in values)
            and any(isinstance(value, float) for value in values)):
        total = round(sum((Decimal(str(value)) for value in values), Decimal()), 2)
        return float(total)
    return round(sum(values), 2)
