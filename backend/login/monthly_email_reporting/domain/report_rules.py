"""Fixed values and pure rules of the monthly learner email report: page and export limits, outcomes, identity sources, learner types, open states, query-parameter parsing, rates, campaign status, tracking state and metric shaping; no I/O.

Moved from login/monthly_email_analytics.py unchanged.
"""
import re
from datetime import date
from zoneinfo import ZoneInfo


BUSINESS_TZ = ZoneInfo("Europe/London")
DEFAULT_PAGE_SIZE = 25
MAX_PAGE_SIZE = 200
#: A CSV larger than this is refused rather than built in memory. The whole
#: campaign history is a few hundred rows a month, so this is generous.
EXPORT_MAX_ROWS = 20000
MAX_SEARCH_LENGTH = 120
#: n8n's send-attempt limit; a failed row below it with a retry time is not final.
MAX_SEND_ATTEMPTS = 3
#: Reporting outcome of a delivery: the stored status, except that a failed row
#: with a scheduled retry is ``retry_scheduled`` and ``failed`` means final.
DELIVERY_OUTCOMES = ("sent", "retry_scheduled", "failed", "uncertain", "skipped", "pending", "processing")
IDENTITY_SOURCES = ("learners", "legacy_mapped", "legacy_unmapped")
LEARNER_TYPES = ("apprenticeship", "commercial", "unknown")
OPEN_STATES = ("opened", "not_opened", "not_tracked")
MONTH_PATTERN = re.compile(r"\A(\d{4})-(0[1-9]|1[0-2])\Z")
FILTER_VALUE_PATTERN = re.compile(r"\A[\w .:/()&'-]{1,120}\Z")


class BadRequest(ValueError):
    """A query parameter the endpoint cannot honour."""


def parse_month(value, *, required=False):
    """``YYYY-MM`` -> first-of-month ``date``; empty -> None."""
    text = (value or "").strip()
    if not text or text == "all":
        if required:
            raise BadRequest("Choose a campaign month (YYYY-MM).")
        return None
    match = MONTH_PATTERN.match(text)
    if not match:
        raise BadRequest("Month must be in YYYY-MM format.")
    return date(int(match.group(1)), int(match.group(2)), 1)


def _choice(query, name, allowed):
    value = (query.get(name) or "").strip()
    if not value:
        return None
    if value not in allowed:
        raise BadRequest(f"Unsupported value for {name}.")
    return value


def _free_value(query, name):
    """A programme or cohort id: bound as a parameter, but still length/shape checked."""
    value = (query.get(name) or "").strip()
    if not value:
        return None
    if value == "__none__":
        return value
    if not FILTER_VALUE_PATTERN.match(value):
        raise BadRequest(f"Unsupported value for {name}.")
    return value


def _search(query):
    value = (query.get("q") or "").strip()[:MAX_SEARCH_LENGTH]
    if not value:
        return None
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def paging(request):
    try:
        page = max(1, int(request.GET.get("page", 1)))
    except (TypeError, ValueError):
        page = 1
    try:
        size = int(request.GET.get("pageSize", DEFAULT_PAGE_SIZE))
    except (TypeError, ValueError):
        size = DEFAULT_PAGE_SIZE
    return page, max(1, min(size, MAX_PAGE_SIZE))


def _rate(numerator, denominator):
    if not denominator:
        return None
    return round(numerator / denominator * 100, 1)


def campaign_status(metrics, *, batch_initialised=False):
    """Plain-language state of a month, derived only from recorded outcomes."""
    if not metrics.get("recipients"):
        return "initialised" if batch_initialised else "no_data"
    # A scheduled retry is unfinished work, exactly like a pending row.
    unfinished = metrics.get("pending", 0) + metrics.get("processing", 0) + metrics.get("retry_scheduled", 0)
    if unfinished > 0:
        return "in_progress"
    if metrics.get("uncertain", 0) > 0:
        return "needs_review"
    if metrics.get("failed", 0) > 0:
        return "completed_with_failures"
    return "completed"


def tracking_state(metrics):
    sent = metrics.get("sent", 0)
    tracked = metrics.get("tracked_sent", 0)
    if not sent:
        return "no_sent"
    if not tracked:
        return "not_tracked"
    if tracked < sent:
        return "partial"
    return "tracked"


def shape_metrics(metrics):
    """Raw aggregate row -> API metrics. Open figures are null when untracked."""
    sent = int(metrics.get("sent") or 0)
    failed = int(metrics.get("failed") or 0)
    uncertain = int(metrics.get("uncertain") or 0)
    tracked = int(metrics.get("tracked_sent") or 0)
    opened = int(metrics.get("opened") or 0)
    resolved = sent + failed + uncertain
    has_tracking = tracked > 0
    return {
        "recipients": int(metrics.get("recipients") or 0),
        "sent": sent,
        # Final failures only (no retry left or none scheduled).
        "failed": failed,
        "retryScheduled": int(metrics.get("retry_scheduled") or 0),
        "uncertain": uncertain,
        "skipped": int(metrics.get("skipped") or 0),
        "pending": int(metrics.get("pending") or 0),
        "processing": int(metrics.get("processing") or 0),
        "mapped": int(metrics.get("mapped") or 0),
        "unmapped": int(metrics.get("unmapped") or 0),
        "retried": int(metrics.get("retried") or 0),
        # Sent / (sent + final failures + uncertain). Skipped rows were
        # deliberately not sent; pending, processing and scheduled-retry rows
        # have no final outcome yet, so they are in neither side. Uncertain
        # counts against success: Gmail acceptance was never confirmed.
        "sendSuccessRate": _rate(sent, resolved),
        "trackingState": tracking_state({"sent": sent, "tracked_sent": tracked}),
        "trackedSent": tracked if has_tracking else None,
        "untrackedSent": sent - tracked if has_tracking else None,
        "uniqueOpened": opened if has_tracking else None,
        "uniqueOpenRate": _rate(opened, tracked) if has_tracking else None,
        "totalOpens": int(metrics.get("total_opens") or 0) if has_tracking else None,
        "recipientsCurrentlyUnsubscribed": int(metrics.get("currently_unsubscribed") or 0),
        "lastSentAt": _iso(metrics.get("last_sent_at")),
        "lastOpenedAt": _iso(metrics.get("last_opened_at")) if has_tracking else None,
    }


def _iso(value):
    return value.isoformat() if value is not None else None


def _month_key(value):
    return value.strftime("%Y-%m") if value else None
