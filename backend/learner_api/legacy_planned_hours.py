"""Learner-specific planned hours for materials imported from the old LMS.

Always project from the stored module hours. Never write the multiplied value
back to a shared module or change recorded learning time.
"""
from datetime import date
import re

from .subject_dates import as_date


def planned_hours(subject_id, module, owner):
    hours = module.get('total_otjh')
    if hours is None or not subject_id.startswith('legacy:'):
        return hours
    start = as_date((owner or {}).get('start_date'))
    if start is None:
        return hours
    if start < date(2026, 2, 1):
        return hours * 6
    programme = str((owner or {}).get('programme') or '').casefold()
    if re.search(r'\bpcp\b|\bproject controls? professional\b', programme):
        return hours * 9
    if re.search(r'\bmarketing\b', programme):
        return hours * 8
    # No post-cutoff coefficient has been specified for other programmes.
    return hours
