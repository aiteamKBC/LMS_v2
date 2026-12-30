"""Shared SQL of the report: delivery and unsubscribe sources, metrics, sorts, filters and filter options.

Moved from login/monthly_email_analytics.py unchanged.
"""
from curriculum_api.programme_name_sql import programme_name_sql
from login.monthly_email_reporting.domain.report_rules import (
    BadRequest,
    DELIVERY_OUTCOMES,
    IDENTITY_SOURCES,
    LEARNER_TYPES,
    MAX_SEND_ATTEMPTS,
    OPEN_STATES,
    _choice,
    _free_value,
    _search,
    parse_month,
)
from login.monthly_email_reporting.infrastructure.read_only_access import _fetch_all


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
