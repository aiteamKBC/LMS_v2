"""Project plan-builder rows into the ledger wire shape.

The Learner Journal / Activity Log stay pure viewers: ``ledger_views`` calls
into this module to (1) append each learner's plan rows in the exact
``LiveActivity`` shape the frontend already consumes, (2) suppress the mirror
rows a plan row supersedes (same material / same attendance session — the
no-double-counting contract), and (3) fold plan aggregates into the cohort
response so the search table, journal header stats, month pickers and the PDF
all see the plan.

Bucketing rule (fixed by design): a plan row always buckets under its PLAN
month (``plan_months.calendar_month``) — completion_date is displayed on the
row but never moves it between months, so signed months stay stable.

The code now lives in ``manual_audit_api/plan_overlay/``: plan_values and
plan_merge (domain), plan_storage, learner_plan_rows, cohort_overlay and
activity_detail (infrastructure). This module re-exports every name, so existing
imports keep working. Nothing patches names here, so there is no attribute
forwarding.
"""

from manual_audit_api.plan_overlay.domain.plan_values import (  # noqa: F401 - compatibility exports
    _ksbs_dict,
    _month_label,
    _resolve_date,
    activity_content_url,
    parse_plan_key,
)
from manual_audit_api.plan_overlay.domain.plan_merge import (  # noqa: F401 - compatibility exports
    merge_learner_months,
    suppress_claimed_mirror_rows,
)
from manual_audit_api.plan_overlay.infrastructure.plan_storage import (  # noqa: F401 - compatibility exports
    _SLUG_SQL,
    _TABLES_READY,
    _ensure_ready,
)
from manual_audit_api.plan_overlay.infrastructure.learner_plan_rows import (  # noqa: F401 - compatibility exports
    _PLAN_ROWS_SQL,
    _plan_row_payload,
    plan_rows_for_learner,
)
from manual_audit_api.plan_overlay.infrastructure.cohort_overlay import (  # noqa: F401 - compatibility exports
    _CLAIMED_ATTENDANCE_SQL,
    _CLAIMED_LMS_COUNT_SQL,
    _PLAN_AGGREGATE_SQL,
    plan_cohort_overlay,
)
from manual_audit_api.plan_overlay.infrastructure.activity_detail import (  # noqa: F401 - compatibility exports
    plan_activity_detail,
    resolve_plan_material_lms_id,
)
