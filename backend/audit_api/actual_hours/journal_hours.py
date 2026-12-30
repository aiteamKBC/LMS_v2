"""Calculated actual hours for the Learner Journal's **Activity log** rows.

The journal's Activity log is the employee-arranged ledger
(``Learner.learner_journal_rows``) — a different table
from ``Last_audit.activity_actual_hours``, with its own ``actual_hours`` column,
which is the one shown in the report.

What this module does, on one learner and one month at a time:

* computes a value per row from the reference plus an offset drawn from
  -15/-10/-5/0/+5/+10/+15 minutes —
  ``reading+quiz`` → 29 minutes + offset, snapped to the nearest 5 minutes so
  the report reads 15/20/25/30/35/40 rather than 14/19/24/29/34/39/44 (the top
  offset would snap to 45, one minute past the contract's 44-minute normal
  bound, so it steps back to 40),
  ``video``/``audio`` → **exactly** the activity's configured media duration.
  It is a real length, so it is neither offset nor snapped: the actual hours are
  the media's own runtime. Audio carries no duration in the source data
  (``configured_duration_min`` is null for every audio activity), so audio rows
  are reported as skipped rather than given an invented figure;

  The offset therefore applies to ``reading+quiz`` only. Two modes: ``fixed``
  applies the one offset the auditor picked to every such row, and ``spread``
  (the default) gives each row its own offset from the permitted set. ``spread`` is **derived, not random**: the offset comes from a
  SHA-256 of the row's own identity, so the same row always gets the same
  offset, a re-run reproduces the month exactly, and the result is auditable
  rather than a number nobody can explain twice.
* leaves any row whose ``timestamp_label`` carries a genuine
  ``HH:MM:SS-HH:MM:SS`` range on that elapsed time — a real measurement is never
  shifted by an offset;
* stores it as a **pending proposal**, never as a direct write;
* applies it to the row only when someone presses Approve — and, as everywhere
  else in this feature, the approver must be a different auditor than the
  proposer (enforced in this module and by a database CHECK).

It also fills **planned** hours for reading-only rows: Aptem's own plan carries
components whose name contains "LMS" (e.g. "February - LMS Activity",
"Implementation & Exam Prep - Portfolio Management (LMS Activity)"), each with
its own planned hours and due date. Those are read from the fetched Aptem plan
(the preserved historical component JSON) and bucketed by the component's due date;
their planned hours for the month are shared across that month's reading-only
activities — the ones
that are a reading with no quiz attached.

``attendance`` and ``assignment`` rows are never touched: attendance carries the
register's own hours and assignment hours come from Aptem.

The code now lives in ``audit_api/activity_journal/`` (domain values, the
infrastructure reads, and the calculate/decide use cases); this module
re-exports it so ``journal_hours.<name>`` keeps working.
"""

from __future__ import annotations

import hashlib  # noqa: F401 - compatibility exports
from decimal import Decimal  # noqa: F401 - compatibility exports

from django.db import DatabaseError  # noqa: F401 - compatibility exports
from learner_api.aptem_identity import APTEM_IDENTITY_CTES  # noqa: F401 - compatibility exports

from . import rules  # noqa: F401 - compatibility exports
from .service import ServiceError  # noqa: F401 - compatibility exports
from audit_api.activity_journal.domain.journal_values import (  # noqa: F401 - compatibility exports
    BASIS_ELAPSED,
    BASIS_MEDIA,
    BASIS_REFERENCE,
    CALCULATION_FIELDS,
    ELIGIBLE_CATEGORIES,
    FIELD_ACTUAL,
    FIELD_BOTH,
    FIELD_PLANNED,
    MAX_JOURNAL_HOURS,
    MODE_FIXED,
    MODE_SPREAD,
    OFFSET_MODES,
    PLANNED_BASIS_LMS_SHARE,
    _fingerprint,
    _reference_seconds,
    _same,
    is_reading_only,
    planned_allocation,
    planned_share,
    row_offset_minutes,
    validate_comment,
    validate_fields,
    validate_offset_minutes,
    validate_offset_mode,
)
from audit_api.activity_journal.infrastructure.journal_reads import (  # noqa: F401 - compatibility exports
    ACTIVITIES,
    HISTORICAL_COMPONENT_SOURCE,
    JOURNAL_REVISION,
    LMS_COMPONENT_PATTERN,
    MANUAL_ROWS,
    _dict_rows,
    history,
    journal_tables_present,
    learner_hour_context,
    lms_components,
    lms_planned_hours,
    pending,
    require_writable_month,
    scope_rows,
)
from audit_api.activity_journal.application.journal_calculation import (  # noqa: F401 - compatibility exports
    calculate,
)
from audit_api.activity_journal.application.journal_decisions import (  # noqa: F401 - compatibility exports
    decide,
)

