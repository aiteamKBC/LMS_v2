"""Run the feedback delivery syncs at most once a minute per scope on reads.

The feedback list, analytics and recipients pages (staff) and a learner's
"my forms" list ran the full module-feedback delivery sync on every GET: the
staff pages for every learner at once. That made them slow (1-5 Dec 2026:
GET feedback/forms/ p95 12.6 s, analytics/ 15 s, my-forms/ 7.5 s) while the
sync only changes anything when a module date passes or a form is published.

The syncs are idempotent, so skipping a repeat within FEEDBACK_SYNC_SECONDS
(default 60; 0 = run on every read) only delays a new delivery by up to that
long. A learner-scoped sync is also skipped while a full sync ran recently.
"""
import logging

from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)

PREFIX = "engagement:feedback-sync:v1:"
ALL = "all"
DEFAULT_SECONDS = 60


def sync_seconds():
    try:
        return max(0, int(getattr(settings, "FEEDBACK_SYNC_SECONDS", DEFAULT_SECONDS)))
    except (TypeError, ValueError):
        return DEFAULT_SECONDS


def run_sync(name, sync, learner_id=None):
    """Call sync(learner_id) (or sync() for everyone) unless it ran recently.

    Returns True if the sync ran. Cache errors never block the sync.
    """
    seconds = sync_seconds()
    scope = ALL if learner_id is None else str(learner_id)
    if seconds:
        try:
            if scope != ALL and cache.get(f"{PREFIX}{name}:{ALL}"):
                return False  # a full sync for everyone ran less than a minute ago
            if not cache.add(f"{PREFIX}{name}:{scope}", 1, seconds):
                return False
        except Exception:
            logger.warning("feedback_sync_throttle_unavailable name=%s", name, exc_info=True)
    if learner_id is None:
        sync()
    else:
        sync(learner_id)
    return True
