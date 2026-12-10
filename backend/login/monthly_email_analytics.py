"""Monthly Learner Emails — read-only reporting for the Super Admin console.

    GET /login_api/admin/monthly-learner-emails/overview/
    GET /login_api/admin/monthly-learner-emails/deliveries/
    GET /login_api/admin/monthly-learner-emails/deliveries/export/
    GET /login_api/admin/monthly-learner-emails/unsubscribes/
    GET /login_api/admin/monthly-learner-emails/unsubscribes/export/

Ownership
---------
n8n sends the monthly learner email, records the open-tracking pixel and owns
the unsubscribe preferences (``automation.monthly_learner_email_*``). The LMS
only *reads* those tables and aggregates them. Nothing here sends mail, calls a
workflow or writes a row: every statement runs inside a transaction that is
switched to ``READ ONLY`` with a local statement timeout before the first query,
so even a mistaken write would be refused by PostgreSQL itself.

This is deliberately separate from ``platform_admin.email_log`` (the Email
Delivery page), which reports the LMS's own invitation and reset mail.

Reporting rules
---------------
* **Gmail acceptance is not inbox delivery.** ``status = 'sent'`` means the
  Gmail API accepted the message and returned a message id. Nothing records
  whether it reached an inbox.
* **An open is a tracking-pixel request, not confirmed reading.** Image proxies
  can load the pixel without a person, and blocked images hide real reads.
* **A failed row is not always final.** n8n retries a Gmail rejection (HTTP
  429) up to 3 attempts: 15 minutes after attempt 1, an hour after attempt 2.
  A ``failed`` row that still has ``next_attempt_at`` set and fewer than 3
  attempts is therefore a *scheduled retry* (outcome ``retry_scheduled``), not a
  final failure. Uncertain outcomes are never retried automatically and are
  reported on their own. Stored statuses are only read, never changed.
* **Only the successful sent attempt counts.** A delivery can have one tracking
  row per attempt; only the row whose ``delivery_id``, ``attempt_number``
  (= the log's ``attempt_count``) and ``claim_id`` all match the sent log row is
  joined. ``(delivery_id, attempt_number)`` is unique, so the join can never
  multiply a delivery.
* **Open rate denominator** is tracked sent deliveries. When a month has no
  tracked sent delivery the open metrics are ``null`` with a reason — never 0.
* **Current, not historical.** Programme, cohort and learner type come from the
  learner's *current* ``"Learner".learners`` row; unsubscribe state is the
  *current* preference table, which keeps no re-subscribe history. The recipient
  address is the historical one stored on the delivery, never the current email.
* **Unmapped history is kept.** The December 2026 delivery with no canonical
  learner id is reported as unmapped; no identity is invented for it.

Never selected: token hashes, claim ids, n8n execution ids, raw error text and
legacy enrolment ids.
"""
from __future__ import annotations

import csv
import io
import logging
import re
from contextlib import contextmanager
from datetime import date
from zoneinfo import ZoneInfo

from django.db import DatabaseError, connections, transaction
from django.http import HttpResponse, JsonResponse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from curriculum_api.programme_name_sql import programme_name_sql

from .models import ROLE_ADMIN
from .permissions import require_role

logger = logging.getLogger(__name__)

DB_ALIAS = "enrolment"
STATEMENT_TIMEOUT_MS = 10000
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


# ---------------------------------------------------------------------------
# Read-only database access
# ---------------------------------------------------------------------------

@contextmanager
def read_only_cursor():
    """Yield a cursor inside a READ ONLY transaction with a statement timeout.

    The transaction is REPEATABLE READ, so every statement of one response sees
    the same snapshot: while n8n is sending, the headline figures, trend,
    programme rows, a table's count and its rows cannot drift apart.
    ``SET LOCAL`` keeps the timeout scoped to this transaction, which matters on
    Neon's transaction pooler where the server connection is shared.

    The isolation level can only be chosen by a transaction's first statement.
    Inside a caller's existing transaction (no view here does that) the access
    mode is still forced to READ ONLY -- PostgreSQL allows that at any point --
    and the snapshot is the caller's.
    """
    connection = connections[DB_ALIAS]
    nested = connection.in_atomic_block
    with transaction.atomic(using=DB_ALIAS):
        with connection.cursor() as cursor:
            if nested:
                cursor.execute("SET TRANSACTION READ ONLY")
            else:
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            cursor.execute(f"SET LOCAL statement_timeout = {int(STATEMENT_TIMEOUT_MS)}")
            yield cursor


def _fetch_all(cursor, sql, params=()):
    cursor.execute(sql, list(params))
    columns = [column[0] for column in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def _fetch_one(cursor, sql, params=()):
    rows = _fetch_all(cursor, sql, params)
    return rows[0] if rows else {}


# ---------------------------------------------------------------------------
# Shared SQL
# ---------------------------------------------------------------------------

#: One row per delivery, joined to at most one tracking row, one learner row and
#: scalar subqueries — so it can never duplicate a delivery.
DELIVERY_SOURCE_SQL = f"""
SELECT
  log.id                                   AS delivery_id,
  log.campaign_month                       AS campaign_month,
  log.status                               AS status,
  CASE
    WHEN log.status = 'failed' AND log.next_attempt_at IS NOT NULL
     AND log.attempt_count < {int(MAX_SEND_ATTEMPTS)} THEN 'retry_scheduled'
    ELSE log.status
  END                                      AS outcome,
  log.next_attempt_at                      AS next_attempt_at,
  log.identity_source                      AS identity_source,
  log.learner_id                           AS learner_id,
  log.email                                AS recipient_email,
  log.sent_at                              AS sent_at,
  log.attempt_count                        AS attempt_count,
  log.updated_at                           AS updated_at,
  (tracking.id IS NOT NULL)                AS tracked,
  tracking.open_count                      AS open_count,
  tracking.first_opened_at                 AS first_opened_at,
  tracking.last_opened_at                  AS last_opened_at,
  CASE
    WHEN log.status <> 'sent' THEN 'not_applicable'
    WHEN tracking.id IS NULL THEN 'not_tracked'
    WHEN tracking.open_count > 0 THEN 'opened'
    ELSE 'not_opened'
  END                                      AS open_state,
  learner.full_name                        AS learner_name,
  NULLIF(btrim(coalesce(learner.programme_id, '')), '') AS programme_id,
  NULLIF({programme_name_sql('learner')}, '') AS programme_name,
  NULLIF(btrim(coalesce(learner.cohort_id, '')), '') AS cohort_id,
  (SELECT max(cohort.cohort_name) FROM curriculum.cohorts cohort
     WHERE cohort.cohort_id = learner.cohort_id) AS cohort_name,
  CASE
    WHEN learner.id IS NULL THEN NULL
    WHEN lower(btrim(coalesce(learner.learner_type, ''))) IN ('apprenticeship', 'commercial')
      THEN lower(btrim(learner.learner_type))
    ELSE 'unknown'
  END                                      AS learner_type,
  EXISTS (
    SELECT 1 FROM automation.monthly_learner_email_unsubscribes unsub
    WHERE (log.learner_id IS NOT NULL AND unsub.learner_id = log.learner_id)
       OR unsub.email = log.email
  )                                        AS currently_unsubscribed
FROM automation.monthly_learner_email_log log
LEFT JOIN automation.monthly_learner_email_tracking tracking
  ON log.status = 'sent'
 AND tracking.delivery_id = log.id
 AND tracking.attempt_number = log.attempt_count
 AND tracking.claim_id = log.claim_id
LEFT JOIN "Learner".learners learner ON learner.id = log.learner_id
WHERE log.record_type = 'delivery'
"""

UNSUBSCRIBE_SOURCE_SQL = f"""
SELECT
  unsub.identity_source                    AS identity_source,
  unsub.learner_id                         AS learner_id,
  unsub.email                              AS email,
  unsub.unsubscribed_at                    AS unsubscribed_at,
  to_char(date_trunc('month', unsub.unsubscribed_at AT TIME ZONE 'Europe/London'), 'YYYY-MM')
                                           AS unsubscribed_month,
  learner.full_name                        AS learner_name,
  NULLIF(btrim(coalesce(learner.programme_id, '')), '') AS programme_id,
  NULLIF({programme_name_sql('learner')}, '') AS programme_name,
  NULLIF(btrim(coalesce(learner.cohort_id, '')), '') AS cohort_id,
  (SELECT max(cohort.cohort_name) FROM curriculum.cohorts cohort
     WHERE cohort.cohort_id = learner.cohort_id) AS cohort_name,
  CASE
    WHEN learner.id IS NULL THEN NULL
    WHEN lower(btrim(coalesce(learner.learner_type, ''))) IN ('apprenticeship', 'commercial')
      THEN lower(btrim(learner.learner_type))
    ELSE 'unknown'
  END                                      AS learner_type
FROM automation.monthly_learner_email_unsubscribes unsub
LEFT JOIN "Learner".learners learner ON learner.id = unsub.learner_id
"""

#: Aggregate one grouping of the delivery source. Unique counts only — each
#: source row is exactly one delivery. ``failed`` is final failures only;
#: scheduled retries are counted apart and uncertain is never merged in.
METRICS_SELECT_SQL = """
  count(*)                                                        AS recipients,
  count(*) FILTER (WHERE status = 'sent')                         AS sent,
  count(*) FILTER (WHERE outcome = 'failed')                      AS failed,
  count(*) FILTER (WHERE outcome = 'retry_scheduled')             AS retry_scheduled,
  count(*) FILTER (WHERE status = 'uncertain')                    AS uncertain,
  count(*) FILTER (WHERE status = 'skipped')                      AS skipped,
  count(*) FILTER (WHERE status = 'pending')                      AS pending,
  count(*) FILTER (WHERE status = 'processing')                   AS processing,
  count(*) FILTER (WHERE learner_id IS NOT NULL)                  AS mapped,
  count(*) FILTER (WHERE learner_id IS NULL)                      AS unmapped,
  count(*) FILTER (WHERE attempt_count > 1)                       AS retried,
  count(*) FILTER (WHERE status = 'sent' AND tracked)             AS tracked_sent,
  count(*) FILTER (WHERE status = 'sent' AND tracked AND open_count > 0) AS opened,
  coalesce(sum(open_count) FILTER (WHERE status = 'sent' AND tracked), 0) AS total_opens,
  count(*) FILTER (WHERE currently_unsubscribed)                  AS currently_unsubscribed,
  max(sent_at)                                                    AS last_sent_at,
  max(updated_at)                                                 AS last_updated_at,
  max(last_opened_at) FILTER (WHERE status = 'sent' AND tracked)  AS last_opened_at
"""

DELIVERY_SORTS = {
    "learner": "learner_name",
    "learnerId": "learner_id",
    "email": "recipient_email",
    "programme": "programme_name",
    "cohort": "cohort_name",
    "learnerType": "learner_type",
    "status": "outcome",
    "sentAt": "sent_at",
    "attempts": "attempt_count",
    "opens": "open_count",
    "firstOpen": "first_opened_at",
    "lastOpen": "last_opened_at",
    "month": "campaign_month",
}
UNSUBSCRIBE_SORTS = {
    "learner": "learner_name",
    "learnerId": "learner_id",
    "email": "email",
    "programme": "programme_name",
    "cohort": "cohort_name",
    "learnerType": "learner_type",
    "unsubscribedAt": "unsubscribed_at",
    "identitySource": "identity_source",
}


# ---------------------------------------------------------------------------
# Parameter parsing
# ---------------------------------------------------------------------------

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


def _ordering(query, sorts, default_key, default_dir):
    key = query.get("sort") or default_key
    if key not in sorts:
        raise BadRequest("Unsupported sort column.")
    direction = (query.get("dir") or default_dir).lower()
    if direction not in ("asc", "desc"):
        raise BadRequest("Sort direction must be asc or desc.")
    column = sorts[key]
    # Missing values always sort last, in either direction, so "Unmapped" or
    # "never opened" rows never crowd the top of a sorted table.
    return f"{column} {direction.upper()} NULLS LAST"


def _segment_filters(query, conditions, params):
    """Programme / cohort / learner type / identity source — shared by every view."""
    # "__none__" means a *mapped* learner whose current record has no programme
    # or cohort. An unmapped identity has no learner record at all and is found
    # through the identity-source filter instead.
    programme = _free_value(query, "programme")
    if programme == "__none__":
        conditions.append("(learner_id IS NOT NULL AND programme_id IS NULL)")
    elif programme:
        conditions.append("programme_id = %s")
        params.append(programme)
    cohort = _free_value(query, "cohort")
    if cohort == "__none__":
        conditions.append("(learner_id IS NOT NULL AND cohort_id IS NULL)")
    elif cohort:
        conditions.append("cohort_id = %s")
        params.append(cohort)
    learner_type = _choice(query, "learnerType", LEARNER_TYPES)
    if learner_type:
        conditions.append("learner_type = %s")
        params.append(learner_type)
    identity = _choice(query, "identitySource", IDENTITY_SOURCES)
    if identity:
        conditions.append("identity_source = %s")
        params.append(identity)


def _where(conditions):
    return f"WHERE {' AND '.join(conditions)}" if conditions else ""


def delivery_filters(query, *, include_month=True, include_row_filters=True):
    """WHERE clause + params over ``DELIVERY_SOURCE_SQL`` columns.

    ``include_month=False`` gives the same population across every month, which
    is what a trend needs; ``include_row_filters=False`` keeps only the segment
    (programme / cohort / learner type / identity source) used by the overview.
    """
    conditions, params = [], []
    if include_month:
        month = parse_month(query.get("month"))
        if month:
            conditions.append("campaign_month = %s")
            params.append(month)
    _segment_filters(query, conditions, params)
    if include_row_filters:
        # The filter is on the reporting outcome, so "failed" means final
        # failures and "retry_scheduled" finds the failures still being retried.
        status = _choice(query, "status", DELIVERY_OUTCOMES)
        if status:
            conditions.append("outcome = %s")
            params.append(status)
        opened = _choice(query, "opened", OPEN_STATES)
        if opened:
            conditions.append("open_state = %s")
            params.append(opened)
        unsubscribed = _choice(query, "unsubscribed", ("yes", "no"))
        if unsubscribed:
            conditions.append("currently_unsubscribed" if unsubscribed == "yes" else "NOT currently_unsubscribed")
        search = _search(query)
        if search:
            conditions.append(
                "(learner_name ILIKE %s OR recipient_email ILIKE %s OR learner_id::text ILIKE %s)"
            )
            params.extend([search, search, search])
    return conditions, params


def unsubscribe_filters(query, *, include_month=True, include_search=True):
    conditions, params = [], []
    if include_month:
        month = parse_month(query.get("month"))
        if month:
            conditions.append("unsubscribed_month = %s")
            params.append(month.strftime("%Y-%m"))
    _segment_filters(query, conditions, params)
    search = _search(query) if include_search else None
    if search:
        conditions.append("(learner_name ILIKE %s OR email ILIKE %s OR learner_id::text ILIKE %s)")
        params.extend([search, search, search])
    return conditions, params


# ---------------------------------------------------------------------------
# Derived metrics
# ---------------------------------------------------------------------------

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


def _error(message, status, code=None):
    payload = {"error": message}
    if code:
        payload["code"] = code
    return JsonResponse(payload, status=status)


def _guarded(view):
    """Turn parameter and database failures into honest JSON errors."""
    def wrapped(request, *args, **kwargs):
        try:
            return view(request, *args, **kwargs)
        except BadRequest as exc:
            return _error(str(exc), 400, code="bad_request")
        except DatabaseError as exc:
            # Only the view, the exception class and the SQLSTATE code: a
            # driver message can quote parameter values (an email, a name), so
            # neither the message, the SQL, the parameters nor a traceback is
            # logged.
            cause = exc.__cause__ or exc
            logger.error(
                "monthly learner email analytics: %s could not read data (%s, sqlstate=%s)",
                view.__name__, type(cause).__name__, getattr(cause, "sqlstate", None) or "unknown",
            )
            return _error(
                "The monthly learner email data could not be read. No figures are shown rather than partial ones.",
                502,
                code="database_unavailable",
            )
    wrapped.__name__ = view.__name__
    wrapped.__doc__ = view.__doc__
    return wrapped


# ---------------------------------------------------------------------------
# Overview
# ---------------------------------------------------------------------------

def _filter_options(cursor):
    """Programmes and cohorts that appear on any delivery or unsubscribe."""
    rows = _fetch_all(
        cursor,
        f"""
        SELECT DISTINCT programme_id, programme_name, cohort_id, cohort_name
        FROM (
          SELECT programme_id, programme_name, cohort_id, cohort_name FROM ({DELIVERY_SOURCE_SQL}) d
          UNION ALL
          SELECT programme_id, programme_name, cohort_id, cohort_name FROM ({UNSUBSCRIBE_SOURCE_SQL}) u
        ) options
        """,
    )
    programmes, cohorts = {}, {}
    for row in rows:
        if row["programme_id"]:
            programmes[row["programme_id"]] = row["programme_name"] or row["programme_id"]
        if row["cohort_id"]:
            cohorts[row["cohort_id"]] = row["cohort_name"] or row["cohort_id"]
    return {
        "programmes": sorted(({"id": k, "name": v} for k, v in programmes.items()), key=lambda o: o["name"].lower()),
        "cohorts": sorted(({"id": k, "name": v} for k, v in cohorts.items()), key=lambda o: o["name"].lower()),
        "learnerTypes": list(LEARNER_TYPES),
        "statuses": list(DELIVERY_OUTCOMES),
        "identitySources": list(IDENTITY_SOURCES),
    }


@require_GET
@never_cache
@require_role(ROLE_ADMIN)
@_guarded
def overview(request):
    """Headline figures, trend, funnel and programme comparison for one month."""
    query = request.GET
    requested = parse_month(query.get("month"))
    segment_conditions, segment_params = delivery_filters(query, include_month=False, include_row_filters=False)
    segment_where = _where(segment_conditions)

    with read_only_cursor() as cursor:
        months = [
            row["campaign_month"]
            for row in _fetch_all(
                cursor,
                "SELECT DISTINCT campaign_month FROM automation.monthly_learner_email_log ORDER BY campaign_month DESC",
            )
        ]
        month = requested or (months[0] if months else None)
        batches = {
            row["campaign_month"]: row["created_at"]
            for row in _fetch_all(
                cursor,
                "SELECT campaign_month, created_at FROM automation.monthly_learner_email_log WHERE record_type = 'batch'",
            )
        }
        trend_rows = _fetch_all(
            cursor,
            f"SELECT campaign_month, {METRICS_SELECT_SQL} FROM ({DELIVERY_SOURCE_SQL}) d {segment_where} "
            "GROUP BY campaign_month ORDER BY campaign_month",
            segment_params,
        )
        selected = {}
        programmes = []
        if month:
            month_where = _where(segment_conditions + ["campaign_month = %s"])
            month_params = segment_params + [month]
            selected = _fetch_one(
                cursor,
                f"SELECT {METRICS_SELECT_SQL} FROM ({DELIVERY_SOURCE_SQL}) d {month_where}",
                month_params,
            )
            programmes = _fetch_all(
                cursor,
                f"""SELECT
                      CASE WHEN learner_id IS NULL THEN '__unmapped__' ELSE coalesce(programme_id, '__none__') END AS programme_key,
                      max(programme_name) AS programme_name,
                      {METRICS_SELECT_SQL}
                    FROM ({DELIVERY_SOURCE_SQL}) d {month_where}
                    GROUP BY 1 ORDER BY count(*) DESC, 1""",
                month_params,
            )
        unsubscribe_totals = _fetch_one(
            cursor,
            "SELECT count(*) AS total, max(unsubscribed_at) AS latest FROM automation.monthly_learner_email_unsubscribes",
        )
        options = _filter_options(cursor)

    metrics = shape_metrics(selected) if month else None
    month_has_batch = bool(month and month in batches)
    status = campaign_status(selected or {}, batch_initialised=month_has_batch) if month else "no_data"

    trends = []
    for row in trend_rows:
        shaped = shape_metrics(row)
        trends.append({
            "month": _month_key(row["campaign_month"]),
            "recipients": shaped["recipients"],
            "sent": shaped["sent"],
            "failed": shaped["failed"],
            "retryScheduled": shaped["retryScheduled"],
            "uncertain": shaped["uncertain"],
            "sendSuccessRate": shaped["sendSuccessRate"],
            "trackingState": shaped["trackingState"],
            "trackedSent": shaped["trackedSent"],
            "uniqueOpened": shaped["uniqueOpened"],
            "uniqueOpenRate": shaped["uniqueOpenRate"],
        })

    programme_rows = []
    for row in programmes:
        shaped = shape_metrics(row)
        key = row["programme_key"]
        programme_rows.append({
            "key": key,
            "name": (
                "Unmapped historical delivery" if key == "__unmapped__"
                else "No current programme" if key == "__none__"
                else row["programme_name"] or key
            ),
            "recipients": shaped["recipients"],
            "sent": shaped["sent"],
            "sendSuccessRate": shaped["sendSuccessRate"],
            "trackedSent": shaped["trackedSent"],
            "uniqueOpened": shaped["uniqueOpened"],
            "uniqueOpenRate": shaped["uniqueOpenRate"],
        })

    funnel = None
    if metrics:
        funnel = [
            {"key": "recipients", "label": "Campaign recipients", "value": metrics["recipients"]},
            {"key": "accepted", "label": "Accepted by Gmail", "value": metrics["sent"]},
            {"key": "tracked", "label": "Tracked sent emails", "value": metrics["trackedSent"]},
            {"key": "opened", "label": "Opened (≥1 recorded open)", "value": metrics["uniqueOpened"]},
        ]

    data_updated = [
        value for value in (
            selected.get("last_updated_at") if selected else None,
            selected.get("last_opened_at") if selected else None,
            unsubscribe_totals.get("latest"),
        ) if value is not None
    ]
    return JsonResponse({
        "months": [_month_key(m) for m in months],
        "month": _month_key(month),
        "campaignStatus": status,
        "batchInitialisedAt": _iso(batches.get(month)) if month_has_batch else None,
        "metrics": metrics,
        # Every retained unsubscribe record (records, not people: one person
        # can hold more than one). Not narrowed by the month or any filter.
        "currentUnsubscribes": int(unsubscribe_totals.get("total") or 0),
        "trends": trends,
        "funnel": funnel,
        "programmes": programme_rows,
        "filterOptions": options,
        "dataUpdatedAt": _iso(max(data_updated)) if data_updated else None,
        "generatedAt": timezone.now().isoformat(),
    })


# ---------------------------------------------------------------------------
# Deliveries
# ---------------------------------------------------------------------------

def _delivery_json(row):
    tracked = row["open_state"] in ("opened", "not_opened")
    return {
        "deliveryId": row["delivery_id"],
        "campaignMonth": _month_key(row["campaign_month"]),
        "learnerId": row["learner_id"],
        "learnerName": row["learner_name"],
        "identitySource": row["identity_source"],
        "recipientEmail": row["recipient_email"],
        "programme": {"id": row["programme_id"], "name": row["programme_name"]} if row["programme_id"] else None,
        "cohort": {"id": row["cohort_id"], "name": row["cohort_name"]} if row["cohort_id"] else None,
        "learnerType": row["learner_type"],
        "status": row["status"],
        "outcome": row["outcome"],
        "nextAttemptAt": _iso(row["next_attempt_at"]) if row["outcome"] == "retry_scheduled" else None,
        "sentAt": _iso(row["sent_at"]),
        "attemptCount": row["attempt_count"],
        "openState": row["open_state"],
        "firstOpenedAt": _iso(row["first_opened_at"]) if tracked else None,
        "lastOpenedAt": _iso(row["last_opened_at"]) if tracked else None,
        "openCount": int(row["open_count"]) if tracked else None,
        "currentlyUnsubscribed": bool(row["currently_unsubscribed"]),
    }


def _delivery_rows(cursor, request, *, limit=None, offset=None):
    conditions, params = delivery_filters(request.GET)
    where = _where(conditions)
    order = _ordering(request.GET, DELIVERY_SORTS, "sentAt", "desc")
    count = _fetch_one(cursor, f"SELECT count(*) AS n FROM ({DELIVERY_SOURCE_SQL}) d {where}", params)["n"]
    sql = f"SELECT * FROM ({DELIVERY_SOURCE_SQL}) d {where} ORDER BY {order}, delivery_id DESC"
    row_params = list(params)
    if limit is not None:
        sql += " LIMIT %s OFFSET %s"
        row_params += [limit, offset or 0]
    return count, _fetch_all(cursor, sql, row_params)


@require_GET
@never_cache
@require_role(ROLE_ADMIN)
@_guarded
def deliveries(request):
    page, size = paging(request)
    with read_only_cursor() as cursor:
        count, rows = _delivery_rows(cursor, request, limit=size, offset=(page - 1) * size)
    return JsonResponse({
        "count": count,
        "page": page,
        "pageSize": size,
        "results": [_delivery_json(row) for row in rows],
        "generatedAt": timezone.now().isoformat(),
    })


# ---------------------------------------------------------------------------
# Unsubscribes
# ---------------------------------------------------------------------------

def _unsubscribe_json(row):
    return {
        "learnerId": row["learner_id"],
        "learnerName": row["learner_name"],
        "identitySource": row["identity_source"],
        "email": row["email"],
        "unsubscribedAt": _iso(row["unsubscribed_at"]),
        "programme": {"id": row["programme_id"], "name": row["programme_name"]} if row["programme_id"] else None,
        "cohort": {"id": row["cohort_id"], "name": row["cohort_name"]} if row["cohort_id"] else None,
        "learnerType": row["learner_type"],
    }


def _unsubscribe_rows(cursor, request, *, limit=None, offset=None):
    conditions, params = unsubscribe_filters(request.GET)
    where = _where(conditions)
    order = _ordering(request.GET, UNSUBSCRIBE_SORTS, "unsubscribedAt", "desc")
    count = _fetch_one(cursor, f"SELECT count(*) AS n FROM ({UNSUBSCRIBE_SOURCE_SQL}) u {where}", params)["n"]
    sql = f"SELECT * FROM ({UNSUBSCRIBE_SOURCE_SQL}) u {where} ORDER BY {order}, email ASC"
    row_params = list(params)
    if limit is not None:
        sql += " LIMIT %s OFFSET %s"
        row_params += [limit, offset or 0]
    return count, _fetch_all(cursor, sql, row_params)


@require_GET
@never_cache
@require_role(ROLE_ADMIN)
@_guarded
def unsubscribes(request):
    page, size = paging(request)
    # The trend ignores the month filter and search (the month *is* its axis)
    # but honours the segment filters, so it describes the same population.
    trend_conditions, trend_params = unsubscribe_filters(request.GET, include_month=False, include_search=False)
    trend_where = _where(trend_conditions)
    with read_only_cursor() as cursor:
        count, rows = _unsubscribe_rows(cursor, request, limit=size, offset=(page - 1) * size)
        trend = _fetch_all(
            cursor,
            f"SELECT unsubscribed_month AS month, count(*) AS n FROM ({UNSUBSCRIBE_SOURCE_SQL}) u {trend_where} "
            "GROUP BY 1 ORDER BY 1",
            trend_params,
        )
        totals = _fetch_one(
            cursor,
            f"SELECT count(*) AS total, count(*) FILTER (WHERE learner_id IS NULL) AS unmapped "
            f"FROM ({UNSUBSCRIBE_SOURCE_SQL}) u",
        )
    return JsonResponse({
        "count": count,
        "page": page,
        "pageSize": size,
        "totalCurrent": int(totals.get("total") or 0),
        "unmappedCurrent": int(totals.get("unmapped") or 0),
        "trend": [{"month": row["month"], "count": int(row["n"])} for row in trend],
        "results": [_unsubscribe_json(row) for row in rows],
        "generatedAt": timezone.now().isoformat(),
    })


# ---------------------------------------------------------------------------
# CSV export
# ---------------------------------------------------------------------------

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r", "\n")


def csv_safe(value):
    """Neutralise spreadsheet formula injection (OWASP CSV injection guidance)."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    text = str(value)
    if text.startswith(_FORMULA_PREFIXES):
        return "'" + text
    return text


def _local(value):
    """An instant as Europe/London wall time, for a human-read spreadsheet."""
    if value is None:
        return ""
    return value.astimezone(BUSINESS_TZ).strftime("%Y-%m-%d %H:%M:%S %Z")


OPEN_STATE_LABELS = {
    "opened": "Opened (pixel recorded)",
    "not_opened": "No recorded open",
    "not_tracked": "Not tracked",
    "not_applicable": "Not applicable (not sent)",
}
OUTCOME_LABELS = {
    "sent": "Accepted by Gmail",
    "retry_scheduled": "Failed - retry scheduled",
    "failed": "Failed (final)",
    "uncertain": "Uncertain (not retried)",
    "skipped": "Skipped",
    "pending": "Pending",
    "processing": "Processing",
}


def _csv_response(filename, header, rows):
    buffer = io.StringIO()
    # BOM so Excel opens UTF-8 names correctly.
    buffer.write("﻿")
    writer = csv.writer(buffer)
    writer.writerow(header)
    for row in rows:
        writer.writerow([csv_safe(cell) for cell in row])
    response = HttpResponse(buffer.getvalue(), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response["X-Content-Type-Options"] = "nosniff"
    return response


def _too_large(count):
    return _error(
        f"This export would contain {count} rows, above the {EXPORT_MAX_ROWS}-row limit. Narrow the filters and try again.",
        413,
        code="export_too_large",
    )


@require_GET
@never_cache
@require_role(ROLE_ADMIN)
@_guarded
def deliveries_export(request):
    with read_only_cursor() as cursor:
        count, rows = _delivery_rows(cursor, request, limit=EXPORT_MAX_ROWS + 1, offset=0)
    # Count and rows share one snapshot; checking both still guarantees that a
    # file is never silently cut short.
    if count > EXPORT_MAX_ROWS or len(rows) > EXPORT_MAX_ROWS:
        return _too_large(max(count, len(rows)))
    month = parse_month(request.GET.get("month"))
    header = [
        "Campaign month", "Learner name", "Canonical learner ID", "Identity source",
        "Historical recipient email", "Current programme", "Current cohort", "Current learner type",
        "Delivery outcome", "Next retry (Europe/London)", "Sent at (Europe/London)", "Attempts", "Open tracking",
        "First recorded open (Europe/London)", "Last recorded open (Europe/London)",
        "Total recorded opens", "Currently unsubscribed (historical address or learner ID)",
    ]
    body = []
    for row in rows:
        tracked = row["open_state"] in ("opened", "not_opened")
        body.append([
            _month_key(row["campaign_month"]),
            row["learner_name"] or ("Unmapped historical delivery" if row["learner_id"] is None else ""),
            row["learner_id"],
            row["identity_source"],
            row["recipient_email"],
            row["programme_name"] or row["programme_id"],
            row["cohort_name"] or row["cohort_id"],
            row["learner_type"],
            OUTCOME_LABELS.get(row["outcome"], row["outcome"]),
            _local(row["next_attempt_at"]) if row["outcome"] == "retry_scheduled" else "",
            _local(row["sent_at"]),
            row["attempt_count"],
            OPEN_STATE_LABELS[row["open_state"]],
            _local(row["first_opened_at"]) if tracked else "",
            _local(row["last_opened_at"]) if tracked else "",
            row["open_count"] if tracked else "",
            bool(row["currently_unsubscribed"]),
        ])
    suffix = month.strftime("%Y-%m") if month else "all-months"
    return _csv_response(f"monthly-learner-email-deliveries-{suffix}.csv", header, body)


@require_GET
@never_cache
@require_role(ROLE_ADMIN)
@_guarded
def unsubscribes_export(request):
    with read_only_cursor() as cursor:
        count, rows = _unsubscribe_rows(cursor, request, limit=EXPORT_MAX_ROWS + 1, offset=0)
    if count > EXPORT_MAX_ROWS or len(rows) > EXPORT_MAX_ROWS:
        return _too_large(max(count, len(rows)))
    header = [
        "Learner name", "Canonical learner ID", "Identity source", "Unsubscribed email",
        "Unsubscribed at (Europe/London)", "Current programme", "Current cohort", "Current learner type",
    ]
    body = [[
        row["learner_name"] or ("Unmapped historical identity" if row["learner_id"] is None else ""),
        row["learner_id"],
        row["identity_source"],
        row["email"],
        _local(row["unsubscribed_at"]),
        row["programme_name"] or row["programme_id"],
        row["cohort_name"] or row["cohort_id"],
        row["learner_type"],
    ] for row in rows]
    return _csv_response("monthly-learner-email-unsubscribes-current.csv", header, body)
