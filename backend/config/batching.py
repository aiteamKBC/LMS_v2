"""Fixed batch sizes for scheduled jobs (V2 step H5, WA "Control and limit retry calls").

A scheduled pass takes at most a set number of items, so a backlog (after an
outage, or a busy teaching day) is worked off in steady slices instead of one
long pass that holds database connections and outside APIs for minutes.

Each job has one setting (an environment variable, read in config/settings.py)
with a default and a hard maximum. A bad value falls back to the default; a
value above the maximum is lowered to it.
"""

from __future__ import annotations

from django.conf import settings


def batch_size(name: str, default: int, maximum: int) -> int:
    """The batch size in setting ``name``, between 1 and ``maximum``."""
    try:
        value = int(getattr(settings, name, default))
    except (TypeError, ValueError):
        value = default
    if value < 1:
        value = default
    return max(1, min(value, maximum))
