"""Coach endpoint timing log lines."""

from coach_api.shared.infrastructure.log import logger
from time import perf_counter


def _coach_perf(endpoint, stage, started, *, learner_count=None, **extra):
    payload = {
        "event": "coach_perf", "endpoint": endpoint, "stage": stage,
        "duration_ms": round((perf_counter() - started) * 1000, 2),
    }
    if learner_count is not None:
        payload["learner_count"] = learner_count
    payload.update(extra)
    logger.info("coach_perf %s", payload)
