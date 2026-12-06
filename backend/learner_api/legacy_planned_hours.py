"""Learner-specific planned hours for materials imported from the old LMS.

The target is authored module weeks times weekly hours, not component hours
times weekly hours. Never write the learner's target back to a shared module
or change recorded learning time.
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
    weeks = module.get('weeks_number')
    if isinstance(weeks, bool):
        return None
    try:
        weeks = float(weeks)
    except (TypeError, ValueError, OverflowError):
        return None
    if not isfinite(weeks) or weeks < 0 or not weeks.is_integer():
        return None
    return int(weeks) * weekly_hours


def is_imported_module(subject_id, module):
    return subject_id.startswith('legacy:') or module.get('source_type') == 'mba-legacy'


def project_modules(modules, owner, links=None):
    """Keep learner-specific targets consistent in every module read surface."""
    imported = {link['id']: ref for ref, link in (links or {}).items()
                if ref.startswith('legacy:') and link.get('id')}
    return [{**module, 'total_otjh': planned_hours(imported.get(module['id'], ''), module, owner)}
            for module in modules]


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
