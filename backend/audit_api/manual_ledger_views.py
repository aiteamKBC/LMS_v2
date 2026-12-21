"""Employee-arranged monthly ledger for the auditor-copy workspace.

The audit-copy journal no longer auto-arranges hours from the ``Last_audit``
mirror.  Instead employees build each learner's monthly report by hand: they
pick raw attendance / video / audio / reading+quiz rows (or type an assignment)
and decide the planned and actual hours themselves.  Original planned hours
come only from ``Last_audit.learners.planned_hours_monthly``; actual hours have
no automatic source at all.

Everything the employees arrange is stored in its own schema,
``Learner.learner_journal_rows``, so the ``Last_audit`` mirror stays a pure
read-only import target.  Both schemas live in the same Neon database (the
``audit`` connection alias), which keeps the joins to ``Last_audit`` cheap.

This module is now a compatibility facade over ``audit_api/manual_ledger/``
(domain, infrastructure and api layers). Every moved name is re-exported here so
``urls.py``, the backfill commands, tests and
``mock.patch("audit_api.manual_ledger_views.X")`` keep working unchanged.
"""

from .last_audit_ledger_views import (  # noqa: F401 - callers read these here
    ACTIVITIES,
    ACTIVITY_RESULTS,
    CONNECTION_ALIAS,
    GROUPS,
    GROUP_LEARNERS,
    LEARNERS,
    LEARNER_ATTENDANCE,
    _activity_content_url,
    _as_int,
    _activity_category,
    _connection,
    _dict_rows,
    _duration_min_sql,
    _is_completed,
    _json_list,
    _session_key,
)

from audit_api.manual_ledger.domain.ledger_values import (  # noqa: F401 - views stays the patch point
    ATTENDANCE_SESSION_HOURS,
    CATEGORIES,
    HOURS_COMPLETION_NOTE,
    LEDGER_END_MONTH,
    LMS_INCOMPLETE_NOTE,
    MONTH_RE,
    PATCHABLE_FIELDS,
    ROW_COLUMNS,
    SOURCE_CATEGORIES,
)
from audit_api.manual_ledger.domain.ledger_rules import (  # noqa: F401 - views stays the patch point
    _SOURCE_TIME_RE,
    _TITLE_DATE_RE,
    _actor,
    _clamped_hours,
    _completion_note_for_hours,
    _hours_completion_assignment,
    _mark_on_report,
    _month_label,
    _month_range,
    _num,
    _planned_monthly,
    _readable_status,
    _report_display_name,
    _submission_time,
    _title_date,
)
from audit_api.manual_ledger.domain.row_validation import (  # noqa: F401 - views stays the patch point
    _parse_source_ref,
    _safe_filename,
    _valid_date,
    _valid_hours,
    _valid_month,
    _valid_title,
    _validate_new_row,
    _validate_patch_values,
)
from audit_api.manual_ledger.infrastructure.ledger_tables import (  # noqa: F401 - views stays the patch point
    GROUP_ACTIVITIES,
    INSERT_ROW_PREFIX,
    INSERT_ROW_SQL,
    MANUAL_DOCS,
    MANUAL_ROWS,
    READING_QUIZ_PAIRS,
    ROW_VALUES_PLACEHOLDER,
    _ensure_manual_tables,
    _insert_params,
)
from audit_api.manual_ledger.infrastructure.ledger_reads import (  # noqa: F401 - views stays the patch point
    _activity_durations,
    _attendance_modules,
    _group_names,
    _load_learner,
    _month_is_signed_off,
    _source_attendance_rows,
)
from audit_api.manual_ledger.infrastructure.ledger_documents import (  # noqa: F401 - views stays the patch point
    ASSIGNMENT_CONTAINER,
    EVIDENCE_CONTAINER,
    EVIDENCE_ITEMS,
    MAX_UPLOAD_BYTES,
    _DOC_KIND_RANK,
    _EVIDENCE_BLOB_RE,
    _attach_assignment_evidence_docs,
    _container_checked,
    _doc_payload,
    _documents_by_row,
    _ensure_assignment_container,
    _evidence_doc_identity,
    _paired_docs,
)
from audit_api.manual_ledger.domain.row_payloads import (  # noqa: F401 - views stays the patch point
    _row_payload,
)
from audit_api.manual_ledger.infrastructure.activity_participants import (  # noqa: F401 - views stays the patch point
    _activity_source_participants,
    _attendance_source_participants,
    _companion_reading_part,
    _ledger_participants,
)
from audit_api.manual_ledger.infrastructure.import_candidates import (  # noqa: F401 - views stays the patch point
    _assignment_import_values,
    _collect_import_candidates,
)
from audit_api.manual_ledger.api.ledger_views import (  # noqa: F401 - views stays the patch point
    activity_ledger,
    attendance_options,
    cohort_totals,
    group_activities,
    groups,
    import_candidates,
    reading_quiz_pairs,
    summary,
)
from audit_api.manual_ledger.api.row_views import (  # noqa: F401 - views stays the patch point
    rows,
    rows_auto_import,
    rows_bulk,
)
from audit_api.manual_ledger.api.document_views import (  # noqa: F401 - views stays the patch point
    document_url,
    documents,
)

from .views_compat import forward_attribute_writes  # noqa: E402 - must run after every definition

forward_attribute_writes(__name__, contexts=("manual_ledger",))
