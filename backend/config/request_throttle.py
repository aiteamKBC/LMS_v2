"""Per-person request limits for the heaviest and most expensive endpoints.

Improvement plan REL-6. The WAF (in front of CloudFront) limits requests per
IP address, but the college reaches the LMS through one shared office address,
so a per-IP limit there has to be high. These limits are per signed-in
account instead, and only on paths where a runaway loop, a stuck tab or a
scraper costs real money or database time:

    ai            AI writing checks (each call is an OpenAI request)
    heavy_read    dashboards and reports that take seconds of database time

Fixed windows on the shared Django cache (Valkey), the same pattern as
``mcp_api/ratelimit.py``. A cache outage lets the request through and logs a
warning: these limits protect cost and the database, and must never take the
LMS down on their own.

``REQUEST_THROTTLE_MODE`` (environment):
    off       no counting
    log       count, and log "Request throttle would block" (default)
    enforce   answer 429 with Retry-After once a limit is passed

Start in ``log`` and read the log for a week (CloudWatch Logs Insights:
``filter message like /Request throttle/``) before switching to ``enforce``.
"""
import logging
import re
import time

from django.conf import settings
from django.core.cache import cache
from django.http import JsonResponse

logger = logging.getLogger("request_throttle")

MODES = ("off", "log", "enforce")

#: name -> (limit, window seconds, method, compiled path pattern)
RULES = {
    "ai": (
        30, 600, "POST",
        re.compile(
            r"^/learner_api/reflection/"
            # assignment/check is NOT here: it runs the submission wizard's rule
            # checks (no AI) and the wizard calls it on every step
            r"(proofread|assignment/ai-check|learning-statements)/"
        ),
    ),
    "heavy_read": (
        120, 60, "GET",
        re.compile(
            r"^/(learner_api/training-plan-dashboard/"
            r"|learner_api/overview-week/"
            r"|learner_api/working-hours/holidays/"
            r"|coach_api/coach/dashboard/(learners|summary)"
            r"|curriculum_api/curriculum/learner-directory/progress/)"
        ),
    ),
}

MESSAGES = {
    "ai": "You've used the writing checks a lot in the last few minutes. Please wait a few minutes and try again.",
    "heavy_read": "Too many requests in the last minute. Please wait a moment and try again.",
}


def mode():
    value = str(getattr(settings, "REQUEST_THROTTLE_MODE", "log")).strip().lower()
    return value if value in MODES else "log"


def rule_for(method, path):
    for name, (_limit, _window, rule_method, pattern) in RULES.items():
        if method == rule_method and pattern.match(path):
            return name
    return None


def _who(request):
    account = getattr(request, "login_account", None)
    account_id = getattr(account, "id", None)
    if account_id is not None:
        return f"a{account_id}"
    from login.security import client_ip

    return f"ip{client_ip(request) or 'unknown'}"


def over_limit(name, who, now=None):
    """Count one request; return seconds until the window resets when over the limit, else 0."""
    limit, window, _method, _pattern = RULES[name]
    now = now or time.time()
    slot = int(now // window)
    key = f"rt:{name}:{who}:{slot}"
    try:
        cache.add(key, 0, timeout=window + 5)
        count = cache.incr(key)
    except Exception:  # noqa: BLE001 - the cache must never take requests down
        logger.warning("Request throttle cache unavailable; allowing request", exc_info=True)
        return 0
    if count > limit:
        return max(1, int((slot + 1) * window - now))
    return 0


class RequestThrottleMiddleware:
    """Must sit after ``login.middleware.LoginSessionMiddleware`` (needs ``request.login_account``)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        current = mode()
        if current != "off":
            name = rule_for(request.method, request.path)
            if name:
                who = _who(request)
                retry_after = over_limit(name, who)
                if retry_after:
                    logger.warning(
                        "Request throttle %s: rule=%s who=%s method=%s path=%s",
                        "blocked" if current == "enforce" else "would block",
                        name, who, request.method, request.path,
                    )
                    if current == "enforce":
                        response = JsonResponse(
                            {"error": MESSAGES[name], "code": "throttled"}, status=429
                        )
                        response["Retry-After"] = str(retry_after)
                        response["Cache-Control"] = "no-store"
                        return response
        return self.get_response(request)
