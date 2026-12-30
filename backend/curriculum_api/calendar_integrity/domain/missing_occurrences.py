"""Session numbers reported missing on save, and the targets that can still be verified."""
from __future__ import annotations


def missing_numbers(missing):
    return {int(item.get('sessionNumber') or 0) for item in (missing or []) if int(item.get('sessionNumber') or 0) > 0}


def without_missing(targets, missing):
    """Targets minus the sessions reported missing; what can still be verified."""
    numbers = missing_numbers(missing)
    return [target for target in targets if int(target['session_number']) not in numbers]
