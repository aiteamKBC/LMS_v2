"""Retirement guard for the deleted Coach snapshot scheduler.

The shared read-model outbox/worker owns dashboard projection refresh. This
module remains importable so an old process cannot fail open into recreating or
polling the retired Coach snapshot relations.
"""


def start_scheduler() -> bool:
    """Never start a Coach-specific scheduler."""
    return False
