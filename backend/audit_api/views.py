"""Learner audit endpoints: a facade over audit_api/{learner_audit,signoff,files}/<layer>/.

Every moved name is re-exported here, so urls.py, the management commands, sibling
audit_api modules and ``mock.patch('audit_api.views.<name>')`` keep working
(see views_compat.py).
"""
from .contract_storage import (  # noqa: F401 - existing names for audit_api modules and tests
    azure_connection_parts as _azure_connection_parts,
    azure_service_client as _azure_service_client,
    parse_contract_azure_path as _parse_contract_azure_path,
)
from audit_api.learner_audit.domain.audit_values import (  # noqa: F401 - views stays the patch point
    AUDIT_VERSION,
    DEFAULT_ASSIGNMENT_REPORT_CONTAINER,
    LIVE_SESSION_HOURS,
    SOURCE_DATA_SUMMARY_LIMIT,
)
from audit_api.learner_audit.domain.value_parsing import (  # noqa: F401 - views stays the patch point
    _dedupe_warnings,
    _integer,
    _json_safe,
    _number,
    _parse_json_value,
    _round_hours,
    _text,
    _value_from_keys,
    _warning,
)
from audit_api.learner_audit.domain.audit_dates import (  # noqa: F401 - views stays the patch point
    _date,
    _date_iso,
    _date_warnings,
    _is_future_date,
    _last_day_of_month,
    _month_key,
    _month_label,
    _relevant_date,
    _today,
    _week_key,
)
from audit_api.learner_audit.domain.item_normalisation import (  # noqa: F401 - views stays the patch point
    _aptem_components,
    _assignment_blob_url,
    _assignment_item_rows_from_assignment_rows,
    _assignment_source_rows,
    _attendance_status,
    _lms_items,
    _normalize_aptem_item,
    _normalize_assignment_item,
    _normalize_attendance_item,
    _normalize_lms_item,
    _parse_lms_summary,
    _parse_monthly_hours_map,
    _parse_quiz_summary,
    _prepare_assignment_source_row,
    _programme_key,
    _status_bucket,
    _summary_from_lms_items,
    _summary_from_quiz_items,
)
from audit_api.learner_audit.domain.programme_months import (  # noqa: F401 - views stays the patch point
    _append_item_date_weeks,
    _append_week_items,
    _apply_monthly_planned_totals,
    _empty_signoffs_by_month,
    _field_sources,
    _group_months,
    _group_programme_structure_months,
    _item_in_week,
    _month_summary_from_weeks,
    _normalize_programme_component,
    _programme_structure,
    _programme_week_date,
    _programme_week_shell,
    _snapshot_hash,
    _sum_unique_planned_hours,
    _week_date_from_title,
)
from audit_api.learner_audit.domain.source_data import (  # noqa: F401 - views stays the patch point
    _aptem_month_component,
    _aptem_month_map,
    _aptem_programme,
    _build_student_source_data,
    _lms_components_or_lecture_summaries,
    _lms_module_summary,
    _lms_week,
    _lms_weeks_for_item,
    _programme_modules,
    _programme_tree,
    _source_data_months,
    _split_across_weeks,
)
from audit_api.learner_audit.domain.activity_values import (  # noqa: F401 - views stays the patch point
    _activity_category,
    _activity_matches_category,
    _activity_sources_for_category,
    _activity_stats_from_results,
    _add_activity_stat,
    _compact_activity,
    _empty_activity_stats,
    _learner_list_summary,
    _learner_summary,
    _raw_activity_stats,
    _sort_activity_summaries,
)
from audit_api.learner_audit.infrastructure.audit_tables import (  # noqa: F401 - views stays the patch point
    AUDIT_SCHEMA,
    MAIN_TABLE,
    SIGNOFF_TABLE,
    STUDENT_SOURCE_DATA_COLUMN,
    TEST_RECORD_FILTER_SQL,
    _audit_table_columns,
    _audit_table_exists,
    _can_use_learner_match,
    _first_column,
    _learner_match_select_sql,
    _learner_match_test_filter_sql,
    _quote_column,
    _require_learner_match,
    _rows_from_cursor,
)
from audit_api.learner_audit.infrastructure.source_connections import (  # noqa: F401 - views stays the patch point
    DEFAULT_ASSIGNMENT_DATABASE,
    DEFAULT_KBC_ATTENDANCE_DATABASE,
    _assignment_connection_string,
    _kbc_attendance_connection_string,
)
from audit_api.learner_audit.infrastructure.attendance_source import (  # noqa: F401 - views stays the patch point
    _fetch_kbc_attendance_items,
    _fetch_kbc_attendance_items_for_ids,
    _kbc_attendance_columns,
    _kbc_attendance_table,
)
from audit_api.learner_audit.infrastructure.assignment_source import (  # noqa: F401 - views stays the patch point
    _enrich_assignment_items_with_evidence_details,
    _fetch_assignment_items,
    _fetch_assignment_items_for_ids,
    _fetch_evidence_details_for_ids,
)
from audit_api.learner_audit.infrastructure.monthly_hours import (  # noqa: F401 - views stays the patch point
    MONTHLY_HOURS_SCHEMA,
    MONTHLY_HOURS_TABLE,
    _fetch_monthly_hours,
    _fetch_monthly_hours_for_ids,
)
from audit_api.learner_audit.application.audit_payload import (  # noqa: F401 - views stays the patch point
    _build_audit_payload,
    _learner_activity_summaries,
    _learner_list_detail,
)
from audit_api.learner_audit.api.access import (  # noqa: F401 - views stays the patch point
    _error,
    _has_audit_permission,
)
from audit_api.learner_audit.api.audit_views import (  # noqa: F401 - views stays the patch point
    learner_activity_stats,
    learner_audit,
    learner_audit_list,
)
from audit_api.signoff.domain.signoff_values import (  # noqa: F401 - views stays the patch point
    _signoff_row,
)
from audit_api.signoff.infrastructure.signoff_store import (  # noqa: F401 - views stays the patch point
    _SIGNOFF_TABLE_READY,
    _attach_signoffs,
    _ensure_signoff_table,
)
from audit_api.signoff.api.signoff_views import (  # noqa: F401 - views stays the patch point
    learner_signoff,
)
from audit_api.files.infrastructure.blob_access import (  # noqa: F401 - views stays the patch point
    _blob_client_with_fallback,
    _signed_blob_url,
)
from audit_api.files.api.file_views import (  # noqa: F401 - views stays the patch point
    audit_blob,
    contract_file,
    evidence_file,
)


from .views_compat import forward_attribute_writes  # noqa: E402 - must run after every definition

forward_attribute_writes(__name__, contexts=("learner_audit", "signoff", "files"))
