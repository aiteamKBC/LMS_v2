from .review_sources import native_review_creation_policy, require_native_review_creation, ReviewCreationBlocked
from .outlook_review_links import (clear_link_marker, guest_booking, event_mailbox, ORGANIZER_NOTICE,
                                  register_lms_review_bookings, review_booking_revision)
from .booking_reservations import booking_version
import json
import logging
from time import perf_counter
import os
import re
import hashlib
import threading
from html import escape
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
# `time` below is datetime.time, so the sleep function is imported under its own
# name to avoid shadowing it.
from time import monotonic, perf_counter, sleep as _sleep
from calendar import monthrange
from datetime import date, datetime, time, timedelta, timezone as datetime_timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from types import SimpleNamespace
from urllib import error as urllib_error
from urllib import parse as urllib_parse
from urllib import request as urllib_request
from uuid import uuid4

import psycopg
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.rows import dict_row
from config.performance import stage as performance_stage
from django.conf import settings
from django.core.cache import cache
from django.db import DatabaseError, IntegrityError, close_old_connections, connections, router, transaction
from django.db.utils import ConnectionDoesNotExist
from django.db.models import Max, Q
from django.db.models.functions import Lower, Trim
from django.http import HttpResponse, HttpResponseRedirect, JsonResponse, StreamingHttpResponse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST, require_http_methods

from coach_api.auth import (
    attributed_write_view,
    authenticated_coach_email,
    authenticated_coach_id,
    coach_access_required,
    is_coach_view_as,
)
from coach_api.errors import coach_error, request_id_for
from coach_api.booking_hours import validate_coach_session_start
from coach_api.cache.learners import (
    acquire_caseload_lock,
    cache_caseload,
    coach_caseload_cache_key,
    coach_caseload_lock_key,
    get_cached_caseload,
    release_caseload_lock,
)
from coach_api.models import CoachAbsenceReport, CoachAttendanceSourceAdjustment, CoachCalendarEvent, CoachCalendarSequence, CoachManualAttendance, ImportedReviewInstance
from coach_api.review_attendance_policy import is_review_event
from coach_api.withdrawn_visibility import (
    is_withdrawn_programme_status,
    visible_coach_events,
    visible_coach_profiles,
)
from coach_api import imported_booking_state
from coach_api.migrated_reviews import (
    EDITABLE_STATUSES as MIGRATED_EDITABLE_STATUSES,
    booking_event_type as migrated_booking_event_type,
    bookable_source_status,
    has_lms_completion_history,
    programme_key as migrated_programme_key,
    render_sections as render_migrated_sections,
    review_family as migrated_review_family,
    source_is_completed as migrated_source_is_completed,
    validate_answers as validate_migrated_answers,
)
from coach_api.migrated_templates import (
    resolve_template as resolve_migrated_template, resolution_metadata,
    snapshot_for as migrated_template_snapshot, snapshot_assignment_valid,
)
from coach_api.services.learners.context import CaseloadRequestContext
from coach_api.validation import (
    ObjectValidator,
    ValidationError,
    parse_json_object,
    validate_month,
    validation_error_response,
)
from coach_api.feedback_edit import (
    EDIT_ACTION, MARKING_FEEDBACK_MAX_LENGTH, NOT_DRAFT, archive_replaced_feedback, save_feedback_edit,
)
from coach_api.feedback_format import feedback_plain_text, sanitize_feedback
from config.retry import retry_call
from config.observability import metric_event
from login.permissions import require_access
from learner_api.evidence_storage import (
    azure_configured,
    blob_url,
    move_blob,
    parse_blob_url,
    resolve_read_url,
)
from learner_api.models import (
    CommercialUser,
    Employer,
    EnrolmentUser,
    LearnerProgressEntry,
    LearnerProfile,
    StaffUser,
    learner_activity_events_relation_exists,
)
from learner_api.constants import ACCESS_COACH, ACCESS_SUPER_ADMIN
from learner_api.ksb_domain import official_progress_relation
from learner_api.ksb_exclusions import and_not_excluded
from learner_api import canonical_learning
# The one audited shape for the submissions table, shared with the two learner
# write paths so all three record the same columns. See submission_audit.
from learner_api.submission_audit import (
    SUBMISSION_AUDIT_COLUMNS,
    record_submission_row,
)
from learner_api.active_users import components_target_to_date, completed_hours_value_from_progress, current_curriculum_ksb_items_for_learner, current_week_label, dedupe_otjh_progress_records, refresh_learner_ksb_snapshot
from learner_api.calendar_connections import (
    booking_conflicts as personal_calendar_booking_conflicts,
)
from learner_api.learner_detail import otjh_status_from_variance, refresh_learner_otjh_snapshot
from learner_api.dashboard_metrics import (read_metrics, load_subject_attempts_bulk,
                                            load_manual_hours_bulk, load_reflection_submissions_bulk,
                                            load_audit_inputs_bulk, load_native_progress_bulk,
                                            load_native_components_bulk, load_planned_hours_documents_bulk,
                                            load_contracts_bulk, load_accepted_ksb_rows_bulk)
from learner_api.dashboard_metrics import load_export_links_bulk
from learner_api.learning_plan import _effective_plan_ids
from learner_api.student_activity import load_direct_progress_records_bulk
from learner_api.ksb_codes import extract_ksb_codes, normalize_ksb_parent_code
from learner_api.progress_rules import progress_record_counts_as_achieved
from audit_api.last_audit_ledger_views import _connection as audit_connection
from learner_api.student_activity_access import student_activity_available
from learner_api import canonical_learning
from learner_api.student_activity_data import read_audit_hour_totals_bulk, read_evidenced_ksb_counts_bulk
from old_otjh.service import ServiceError
from learner_api.attendance import (
    _summarize_attendance,
    combined_attendance_rows,
    fetch_kbc_attendance_rates,
    fetch_kbc_attendance_rows_bulk,
    fetch_recent_kbc_attendance_rows,
)
from learner_api.review_history import REVIEW_TYPES, _sections_by_review, _serialize_review
from learner_api.aptem_review_visibility import ABSENT, UNKNOWN, confirmed_absent_sql, modern_review_state
from learner_api.teams_attendance import fetch_verified_teams_attendance_rows
from curriculum_api.views import (
    slugify as curriculum_slugify,
    actual_cohort_identity,
    actual_group_identity,
    apply_teams_meeting_options,
    attendance_display_name,
    attendance_identity,
    attendance_interval_seconds,
    AUTHORING_COMPONENTS_TABLE,
    AUTHORING_MODULES_TABLE,
    AUTHORING_WEEKS_TABLE,
    active_component_rows,
    active_week_rows,
    authoring_fetch_all,
    authoring_modules_as_training_rows,
    build_module_session_plan,
    COHORT_AUTHORING_DETAILS_TABLE,
    cohort_selected_holidays_by_cohort,
    curriculum_read_scope,
    delivery_days_per_week,
    get_program_config_rows,
    get_training_rows,
    england_non_delivery_reason,
    group_authoring_detail_rows,
    GROUPS_TABLE,
    is_operational_training_row,
    LIVE_SESSION_OCCURRENCES_TABLE,
    LIVE_SESSIONS_TABLE,
    parse_date,
    parse_graph_datetime,
    parse_int,
    parse_json_value,
    program_config_by_id,
    programme_config_by_identifier,
    programme_config_id,
    programme_identity,
    schedule_time_parts,
    teams_meeting_base_path,
    teams_online_meeting_from_join_url,
)
import curriculum_api.review_management.application.instance_answers as review_application_instance_answers
import curriculum_api.review_management.application.instance_creation as review_application_instance_creation
import curriculum_api.review_management.application.instance_definitions as review_application_instance_definitions
import curriculum_api.review_management.application.instance_lifecycle as review_application_instance_lifecycle
import curriculum_api.review_management.application.instance_progress as review_application_instance_progress
import curriculum_api.review_management.application.instance_reopening as review_application_instance_reopening
import curriculum_api.review_management.application.instance_signatures as review_application_instance_signatures
import curriculum_api.review_management.application.learner_occurrences as review_application_learner_occurrences
import curriculum_api.review_management.domain.instance_definitions as review_domain_instance_definitions
import curriculum_api.review_management.domain.instance_rules as review_domain_instance_rules
import curriculum_api.review_management.domain.occurrence_identity as review_domain_occurrence_identity
import curriculum_api.review_management.infrastructure.instance_rows as review_infrastructure_instance_rows
import curriculum_api.review_management.domain.classification as review_domain_classification
from .review_categories import imported_review_category, review_event_category
import curriculum_api.review_management.infrastructure.template_rows as review_infrastructure_template_rows
from learner_api.review_progress_snapshot import (
    UnresolvedTrainingPlanTarget,
    build_progress_snapshot,
)


logger = logging.getLogger(__name__)

# Compatibility export for established imports. URL routing uses the thin
# Dashboard HTTP module directly; canonical rebuild helpers remain below until
# their cross-schema behavior can be split independently.
from .dashboard_view import coach_dashboard
from .shared.domain.values import (  # noqa: F401 - compatibility exports
    to_decimal,
    to_int,
    to_number,
    percentage,
    parse_variance,
    build_initials,
    normalize_email,
    normalize_person_name,
    clean_text,
    EMAIL_ADDRESS_RE,
    clean_email,
    row_value,
    iter_contact_dicts,
    contact_value,
    list_or_empty,
    is_truthy_value,
    parse_jsonish,
)
from .shared.domain.dates import (  # noqa: F401 - compatibility exports
    format_date,
    format_iso_date,
    parse_date_value,
    format_date_value,
    format_iso_date_value,
    parse_time_value,
    format_time_value,
    parse_schedule_date,
    date_only,
)
from .caseload.domain.status import (  # noqa: F401 - compatibility exports
    COACH_RAG_LABELS,
    is_hidden_caseload_programme_status,
    normalize_program_status,
    build_risk_flags,
    determine_performance_status,
    normalize_coach_rag_value,
    format_coach_rag_value,
    build_active_user_risk_flags,
    determine_active_user_status,
    get_lms_row_program_status,
    update_learner_coach_rag,
)
from .caseload.domain.ksb_progress import (  # noqa: F401 - compatibility exports
    count_planned_components,
    activity_completion_key,
    summarize_ksb_breakdown,
    count_completed_components,
    is_evidence_entry,
    derive_evidence_count,
    derive_completed_evidence_count,
    derive_ksb_status,
)
from .caseload.domain.learner_rows import (  # noqa: F401 - compatibility exports
    profile_prefers_apprenticeship_source,
    caseload_schedule_values,
    caseload_profile_start_date,
    caseload_display_start_date,
    latest_learning_activity,
    apply_latest_learning_activity,
    case_file_table_metrics_snapshot,
    restore_case_file_table_metrics,
    apply_aptem_variance_status,
    apply_evidenced_ksb_count,
    apply_attendance_summary,
    serialize_learner,
)
from .monthly_activity.domain.entries import (  # noqa: F401 - compatibility exports
    entry_activity_date,
    entry_is_between,
    reported_minutes,
    format_hours_number,
    monthly_activity_identity,
    monthly_activity_dedupe_identity,
    monthly_learning_type,
    monthly_learning_title,
    ksb_evidence_title,
    monthly_learning_detail,
    monthly_learning_tone,
    monthly_event_display_date,
    monthly_event_is_between,
    monthly_event_matches_learner,
    build_monthly_activity_item,
)
from .monthly_activity.domain.targets import (  # noqa: F401 - compatibility exports
    curriculum_monthly_target_hours_weeks,
    training_plan_has_components,
    training_plan_component_count,
    training_plan_component_id,
    training_plan_expected_otjh_lookup,
    curriculum_monthly_target_hours,
    monthly_target_start_date,
    recent_month_end_dates,
    historical_progress_date,
    training_plan_component_lookup,
    component_expected_otjh_hours,
)
from .attendance.domain.metrics import (  # noqa: F401 - compatibility exports
    ATTENDANCE_INCLUDED_STATUSES,
    should_include_in_attendance_metrics,
    attendance_risk_from_rate,
    attendance_trend_from_records,
    build_trend_point,
    build_attendance_metrics_from_detail_rows,
    empty_attendance_detail_summary,
    build_attendance_detail_summary_payload,
    filter_attendance_detail_summary_data,
    serialize_attendance_learner,
    normalize_attendance_detail_status,
    serialize_attendance_register_row,
    coach_verified_teams_attendance_rows,
)
from .reviews.domain.types import (  # noqa: F401 - compatibility exports
    REVIEW_TYPE_CODE_MCM,
    REVIEW_TYPE_CODE_PROGRESS_REVIEW,
    GENERIC_REVIEW_EVENT_TYPE,
    REVIEW_TYPE_EVENT_TYPES,
    CURRICULUM_REVIEW_EVENT_TYPES,
    review_event_type_for_type_code,
    review_type_event_fields,
    EVENT_TYPE_FALLBACK_TITLES,
    REVIEW_ANCHOR_MISSING_ROW,
    REVIEW_ANCHOR_MISSING_START,
    REVIEW_ANCHOR_INVALID_START,
    _latest_completed_review_date,
)
from .reviews.domain.form_fields import (  # noqa: F401 - compatibility exports
    PROGRESS_REVIEW_RESPONSE_IDS,
    PROGRESS_REVIEW_OPTIONAL_RESPONSE_IDS,
    PROGRESS_REVIEW_REQUIRED_RESPONSE_IDS,
    PROGRESS_REVIEW_RATING_RESPONSE_IDS,
    PROGRESS_REVIEW_YES_NO_RESPONSE_IDS,
    PROGRESS_REVIEW_KEY_THEMES,
    MONTHLY_COACHING_RESPONSE_IDS,
    MONTHLY_COACHING_REQUIRED_RESPONSE_IDS,
    MONTHLY_COACHING_YES_NO_RESPONSE_IDS,
    MONTHLY_COACHING_AGREEMENT_RESPONSE_IDS,
)
from .reviews.domain.imported_forms import (  # noqa: F401 - compatibility exports
    _imported_review_field,
    _IMPORTED_MCM_SECTION_ORDER,
    _imported_mcm_section_rank,
    _imported_progress_metric,
    _migrated_booking_adoption_version,
)
from .marking.domain.rules import (  # noqa: F401 - compatibility exports
    DEFAULT_MARKING_OWNER_ID,
    MARKING_OVERDUE_DAYS,
    MARKING_FEEDBACK_MAX_LENGTH,
    MARKING_KINDS,
)
from .timetable.domain.events import (  # noqa: F401 - compatibility exports
    TIMETABLE_SCHEDULE_SLOTS,
    TIMETABLE_DEFAULT_DURATION_MINUTES,
    CATCH_UP_EVENT_TYPE,
    normalize_schedule_status,
    normalize_schedule_label,
    schedule_status_label,
    build_catchup_template_event_key,
    BOOKED_EVENT_TITLES,
    LMS_INTRODUCTION_EVENT_TYPE,
    LEARNER_BOOKED_EVENT_TYPES,
    COACH_BOOKABLE_EVENT_TYPES,
    BOOKED_EVENT_JSON_TYPES,
    timetable_row_matches_caseload,
    timetable_event_status,
    timetable_priority,
    build_timetable_event,
    extract_progress_review_events,
    extract_mcr_events,
    summarize_timetable_events,
)
from .calendar_booking.domain.policy import (  # noqa: F401 - compatibility exports
    normalize_duration_minutes,
    IDEMPOTENCY_KEY_PATTERN,
    calendar_idempotency_key,
    CALENDAR_GRAPH_SYNC_FIELDS,
)
from .meetings.domain.sync_status import (  # noqa: F401 - compatibility exports
    TEAMS_SYNC_PERMISSION_MESSAGE,
    TEAMS_SYNC_NOT_CONFIGURED_MESSAGE,
    COACH_MEETING_RECORDING,
    COACH_MEETING_LOBBY_BYPASS,
    TEAMS_SYNC_TEMPORARY_MESSAGE,
    TEAMS_SYNC_LINK_MISSING_MESSAGE,
    public_graph_sync_warning,
    GRAPH_DELETE_SUCCESS,
    GRAPH_DELETE_ALREADY_GONE,
    GRAPH_DELETE_NOT_REQUIRED,
    GRAPH_DELETE_FAILED,
)
from .meetings.domain.summaries import (  # noqa: F401 - compatibility exports
    COACH_MEETING_SUMMARY_TYPES,
    compact_text,
    normalized_summary_list,
    normalize_meeting_summary_action,
    BRIEF_SUMMARY_LIMITS,
    BRIEF_SUMMARY_ACTIONS,
    BRIEF_SUMMARY_ACTION_TITLE,
    _brief_action_line,
    _brief_summary_text,
    meeting_summary_plain_text,
    MeetingSummaryContext,
    should_reuse_coach_meeting_summary,
)
from .meetings.domain.transcripts import (  # noqa: F401 - compatibility exports
    COACH_MEETING_TRANSCRIPT_UPLOAD_MAX_BYTES,
    VTT_VOICE_SPAN_RE,
    coach_meeting_transcript_text,
    uploaded_coach_meeting_transcript_text,
    combine_coach_meeting_transcript_rows,
)
from .meetings.domain.attendance import (  # noqa: F401 - compatibility exports
    COACH_MEETING_ATTENDANCE_STATUSES,
    coach_attendance_match_value,
    coach_attendance_record_matches_expected,
    coach_attendance_record_confirms_expected,
    coach_attendance_participant_key,
    normalise_coach_attendance_status,
)
from .meetings.domain.artifacts import (  # noqa: F401 - compatibility exports
    public_coach_meeting_artifact,
    coach_meeting_snapshot_json,
)
from .shared.infrastructure.connections import (  # noqa: F401 - compatibility exports
    DEFAULT_ATTENDANCE_DATABASE,
    ENV_FILE_NAME,
    load_env_file,
    get_aptem_connection_string,
    get_kbc_attendance_connection_string,
)
from .shared.infrastructure.relations import (  # noqa: F401 - compatibility exports
    LEARNER_EVIDENCE_FILES_RELATION_CANDIDATES,
    find_existing_relation,
    relation_schema_and_table,
    quote_sql_identifier,
    relation_columns,
    first_existing_column,
)
from .shared.infrastructure.graph_settings import (  # noqa: F401 - compatibility exports
    MICROSOFT_GRAPH_DEFAULT_SCOPE,
    MICROSOFT_GRAPH_DEFAULT_BASE_URL,
    MICROSOFT_GRAPH_DEFAULT_TIMEZONE,
)
from .caseload.infrastructure.aptem_rows import (  # noqa: F401 - compatibility exports
    fetch_caseload_rows,
)
from .timetable.infrastructure.aptem_rows import (  # noqa: F401 - compatibility exports
    fetch_timetable_source_rows,
)
from .marking.infrastructure.queue_sql import (  # noqa: F401 - compatibility exports
    MARKING_QUEUE_EXCLUDE_DRAFTS_SQL,
    fetch_marking_rows,
    MARKING_QUEUE_LEARNER_NAME_SQL,
    MARKING_QUEUE_PROGRAMME_NAME_SQL,
    MARKING_LEARNER_NAME_SQL,
    MARKING_PROGRAMME_NAME_SQL,
    MARKING_AUDIT_SQL,
    MARKING_QUEUE_COLUMNS,
    MARKING_QUEUE_CANONICAL_OWNER_SQL,
)
from .attendance.infrastructure.kbc import (  # noqa: F401 - compatibility exports
    fetch_attendance_data,
    canonical_attendance_detail_rows,
)
from .caseload.application.ksb_details import (  # noqa: F401 - compatibility exports
    ksb_sort_key,
    ksb_type_label,
    ksb_target_lookup,
    completed_ksb_codes,
    apply_canonical_ksb_evidence,
    build_ksb_completed_details,
)
from .meetings.infrastructure.graph_records import (  # noqa: F401 - compatibility exports
    COACH_MEETING_ARTIFACT_ENDPOINTS,
    COACH_MEETING_ARTIFACTS_RELATION,
    COACH_MEETING_ATTENDANCE_REPORTS_RELATION,
    COACH_MEETING_ATTENDANCE_RELATION,
    COACH_MEETING_SUMMARIES_RELATION,
    graph_datetime_iso,
    serialize_coach_meeting_artifact,
    coach_meeting_attendance_seconds,
    serialize_coach_meeting_attendance_record,
    serialize_coach_meeting_attendance_report,
    coach_meeting_snapshot_datetime,
)
from .absence.application.serializers import (  # noqa: F401 - compatibility exports
    normalize_absence_report_status,
    serialize_absence_report,
)
from .caseload.api.requests import (  # noqa: F401 - compatibility exports
    request_prefers_live_caseload_snapshots,
    _case_file_learner_not_found,
)
from .monthly_activity.application.labels import (  # noqa: F401 - compatibility exports
    monthly_event_type_label,
)
from .shared.infrastructure.perf import (  # noqa: F401 - compatibility exports
    _coach_perf,
)
from .shared.infrastructure.graph_client import (  # noqa: F401 - compatibility exports
    get_graph_settings,
    has_graph_credentials,
    _GRAPH_TOKEN_LOCK,
    _GRAPH_TOKEN_CACHE,
    _GRAPH_TOKEN_SKEW,
    forget_microsoft_graph_token,
    microsoft_graph_token,
    _fetch_microsoft_graph_token,
    microsoft_graph_request,
)
from .shared.infrastructure.databases import (  # noqa: F401 - compatibility exports
    get_learner_db_alias,
    _same_database,
)
from .shared.api.requests import (  # noqa: F401 - compatibility exports
    parse_json_body,
)
from .directory.infrastructure.staff import (  # noqa: F401 - compatibility exports
    coach_staff_display_name,
    staff_assignment_match_key,
    fetch_official_assigned_groups,
)
from .marking.domain.activity_types import (  # noqa: F401 - compatibility exports
    ASSIGNMENT_ACTIVITY_TYPES,
)
from .directory.application.performance import (  # noqa: F401 - compatibility exports
    caseload_counts_by_coach,
    coach_performance_metrics_by_coach,
)
from .directory.api.views import (  # noqa: F401 - compatibility exports
    coach_directory_calendar,
    coach_directory,
)
from .caseload.infrastructure.profiles import (  # noqa: F401 - compatibility exports
    CASELOAD_SOURCE_SKIPPED_FIELDS,
    caseload_source_fields,
    caseload_plan_prefetches,
    install_caseload_retake_time_choices,
    attach_caseload_source_rows,
    fetch_caseload_learner_profiles,
    fetch_caseload_learner_profiles_by_ids,
    fetch_all_learner_profiles,
    _all_learner_profile_prefetches,
    all_learner_profile_keys,
    iter_learner_profile_batches,
    fetch_caseload_dashboard_profiles,
    fetch_caseload_timetable_profiles,
    fetch_caseload_learner_ids,
    fetch_case_file_shell,
    fetch_attendance_caseload_rows,
    fetch_owner_active_learner_profiles,
    fetch_source_schedule_rows,
    resolve_caseload_source_row,
    learner_calendar_source_identity,
    build_learner_profile_map,
    fetch_owner_name,
)
from .caseload.infrastructure.aptem_ids import (  # noqa: F401 - compatibility exports
    ReviewEnrolmentIdentityUnavailable,
    fetch_caseload_aptem_ids,
    resolve_effective_aptem_ids,
    caseload_aptem_ids,
)
from .caseload.application.metrics import (  # noqa: F401 - compatibility exports
    apply_otjh_to_date_metrics,
    caseload_dashboard_progress_projections,
    caseload_completed_ksb_codes,
    learner_activity_feed_entries,
    caseload_latest_learning_activities,
    caseload_evidenced_ksb_counts,
    caseload_audit_hour_totals,
    caseload_canonical_metrics,
    caseload_canonical_attendance,
    caseload_kbc_attendance_rates,
    apply_canonical_learner_metrics,
    apply_audit_hour_totals,
)
from .caseload.application.otjh import (  # noqa: F401 - compatibility exports
    caseload_expected_otjh_batch,
    expected_otjh_from_batch,
    _batch_alias_values,
    parse_month_bounds,
    monthly_target_training_plan,
    progress_entry_history_record,
    caseload_progress_history,
    build_monthly_risk_history,
    dashboard_monthly_risk_history,
    _shared_expected_otjh,
    curriculum_expected_otjh_by_component_id,
    build_otjh_completed_entries,
)
from .caseload.application.serializers import (  # noqa: F401 - compatibility exports
    caseload_curriculum_ksbs,
    serialize_case_file_shell,
    serialize_caseload_learner,
    serialize_caseload_dashboard_learner,
    build_caseload_matchers,
)
from .caseload.application.plan_pacing import (  # noqa: F401 - compatibility exports
    plan_pacing_source,
)
from .reviews.infrastructure.templates import (  # noqa: F401 - compatibility exports
    TIMETABLE_PROGRESS_REVIEW_INTERVAL,
    review_type_fields_by_template,
    review_titles_by_template,
    resolve_curriculum_programme_id,
    resolve_curriculum_review_occurrences,
    resolve_review_display_title,
)
from .timetable.infrastructure.calendar_records import (  # noqa: F401 - compatibility exports
    calendar_record_has_launch_url,
    calendar_record_needs_schedule_repair,
    normalize_calendar_records,
    save_calendar_sync_warning,
    fetch_calendar_event_records,
    imported_review_calendar_rows,
    fetch_catchup_event_records,
    fetch_standalone_event_records,
)
from .timetable.application.events import (  # noqa: F401 - compatibility exports
    build_timetable_event_key,
    learner_employer_attendee,
    assign_timetable_slots,
    build_timetable_summary,
    iterate_generated_schedule_dates,
    generated_event_priority,
    build_catchup_note_lines,
    learner_detail_identity,
    build_catchup_template_event,
    build_catchup_calendar_event,
    build_catchup_scheduler_events,
    build_generated_calendar_event,
    build_booked_calendar_event,
    event_note_lines,
    overlay_calendar_record,
)
from .reviews.application.imported import (  # noqa: F401 - compatibility exports
    _imported_review_has_usable_form,
    _imported_progress_date,
    _imported_progress_snapshot_from_review,
    _imported_review_progress_snapshot,
    _validated_imported_review_planning,
)
from .timetable.application.review_events import (  # noqa: F401 - compatibility exports
    resolve_schedule_window,
    resolve_review_anchor_date,
    log_review_anchor_skip,
    fetch_aptem_review_events,
    fetch_aptem_mcm_profile_ids,
    resolve_coach_review_events,
)
from .caseload.application.dashboard import (  # noqa: F401 - compatibility exports
    dashboard_attendance_rows,
    dashboard_review_history,
    latest_completed_review_dates_from_events,
    dashboard_imported_completed_review_dates,
    dashboard_latest_completed_review_dates,
)
from .caseload.application.evidence import (  # noqa: F401 - compatibility exports
    fetch_evidence_file_queue,
)
from .timetable.application.live_sessions import (  # noqa: F401 - compatibility exports
    build_live_session_calendar_event,
    coach_has_live_session_access,
    live_session_matches_assigned_group,
    live_session_matches_curriculum_scope,
    fetch_cohort_selected_holidays,
    collect_live_session_events,
    collect_tracked_live_session_events,
)
from .caseload.api.views import (  # noqa: F401 - compatibility exports
    coach_imported_review_history,
    coach_learner_case_file,
    _case_file_shell_for_request,
    _case_file_owner_name,
    _case_file_review_events,
    _case_file_next_session,
    coach_learner_case_file_next_session,
    coach_learner_case_file_reviews,
    coach_caseload,
    coach_caseload_coach_rag,
    coach_evidence_awaiting_review,
)
from .attendance.application.learners import (  # noqa: F401 - compatibility exports
    apply_curriculum_attendance_placements,
    should_include_in_attendance_page,
    serialize_attendance_source_learner,
)
from .attendance.infrastructure.details import (  # noqa: F401 - compatibility exports
    fetch_learner_absence_data,
    fetch_attendance_detail_summary_data,
    coach_attendance_register_rows,
    coach_last_four_attendance_rows,
    fetch_attendance_detail_rows,
)
from .attendance.api.views import (  # noqa: F401 - compatibility exports
    serialize_manual_attendance,
    _manual_attendance_learner,
    coach_manual_attendance,
    coach_source_attendance,
    coach_attendance_details,
    coach_attendance,
)
from .absence.application.reports import (  # noqa: F401 - compatibility exports
    fetch_absence_report_attendance_rates,
    fetch_absence_report_attendance_data,
    count_previous_absences_from_detail_rows,
    route_absence_report_evidence,
)
from .absence.api.views import (  # noqa: F401 - compatibility exports
    coach_absence_reports,
)
from .marking.application.serializers import (  # noqa: F401 - compatibility exports
    serialize_marking_row,
    serialize_marking_submission,
    empty_marking_queue_response,
)
from .marking.api.views import (  # noqa: F401 - compatibility exports
    coach_marking_queue,
)
from .monthly_activity.application.learners import (  # noqa: F401 - compatibility exports
    monthly_status_label,
    monthly_event_is_unscheduled,
    monthly_event_tone,
    build_monthly_activity_learner,
    monthly_activity_progress_by_profile,
)
from .timetable.application.generated import (  # noqa: F401 - compatibility exports
    collect_generated_timetable,
    find_generated_timetable_event,
    find_catchup_calendar_record,
    find_catchup_template_event,
)
from .monthly_activity.api.views import (  # noqa: F401 - compatibility exports
    coach_monthly_activity,
)
from .reviews.application.instances import (  # noqa: F401 - compatibility exports
    ReviewTemplateUnavailableError,
    LegacyReviewReconciliationRequiredError,
    require_review_template_for_first_linkage,
    ensure_review_instance_for_calendar_record,
    _review_instance_calendar_record,
    _review_learner_identity,
)
from .reviews.application.status_sync import (  # noqa: F401 - compatibility exports
    _sync_calendar_record_to_review_instance_status,
)
from .meetings.application.summary_payload import (  # noqa: F401 - compatibility exports
    COACH_MEETING_SUMMARY_MODEL,
    COACH_MEETING_SUMMARY_TRANSCRIPT_CHARS,
    default_meeting_summary_payload,
    normalize_meeting_summary_payload,
    meeting_summary_transcript_excerpt,
)
from .meetings.infrastructure.graph_snapshot import (  # noqa: F401 - compatibility exports
    coach_meeting_artifact_record,
    coach_meeting_graph_target,
    coach_meeting_record_learner,
    coach_meeting_expected_attendees,
    build_coach_meeting_attendance_tracker,
    fetch_coach_meeting_transcript_content,
    fetch_coach_meeting_graph_snapshot,
)
from .meetings.infrastructure.stored_snapshots import (  # noqa: F401 - compatibility exports
    coach_meeting_snapshot_tables_ready,
    coach_meeting_artifact_transcript_columns_ready,
    coach_meeting_summaries_table_ready,
    stored_coach_meeting_summary,
    stored_coach_meeting_snapshot,
    stored_coach_meeting_transcript,
    coach_meeting_transcript_selection,
    native_review_summary_transcript_ids,
    stored_coach_meeting_transcript_for_summary,
    persist_coach_meeting_snapshots,
)
from .reviews.application.meeting_summary import (  # noqa: F401 - compatibility exports
    REVIEW_MEETING_SUMMARY_REVIEW_TYPES,
    _review_instance_meeting_summary_context,
    _review_instance_meeting_summary_source,
)
from .reviews.api.access import (  # noqa: F401 - compatibility exports
    _authorized_review_instance,
)
from .meetings.application.summaries import (  # noqa: F401 - compatibility exports
    openai_meeting_summary,
    ensure_coach_meeting_summary,
)
from .reviews.api.views import (  # noqa: F401 - compatibility exports
    coach_aptem_review_reconciliation_preview,
    coach_review_learner_addition_templates,
    coach_review_learner_additions_create,
    coach_review_availability,
    coach_review_outlook_reconcile,
    coach_review_instance_for_event,
    coach_review_instance_previous,
    coach_review_instance_meeting_summary,
)
from .timetable.api.views import (  # noqa: F401 - compatibility exports
    coach_timetable,
)
from .calendar_booking.application.reservations import (  # noqa: F401 - compatibility exports
    coach_learner_personal_calendar_conflicts,
    booking_request_matches_record,
    LEARNER_CALENDAR_LOCK_SCOPE,
    LearnerCalendarConflict,
    LearnerSessionAlreadyBooked,
    lock_learner_calendar,
    ensure_coach_booking_available,
    find_learner_calendar_conflict,
    ensure_learner_calendar_available,
    find_learner_same_session_in_week,
    calendar_record_label,
    calendar_record_slot,
    ensure_learner_session_not_booked_in_week,
    reserve_coach_calendar_booking,
    finalize_calendar_graph_sync,
    CalendarSyncInProgress,
    sync_scheduled_review_instance,
    persist_calendar_sync_reservation,
    _owned_migrated_overlay,
)
from .calendar_booking.infrastructure.graph_events import (  # noqa: F401 - compatibility exports
    PROGRESS_REVIEW_REFRESH_WARNING,
    TEAMS_BODY_DIVIDER_RE,
    graph_attendee_email,
    merge_teams_join_block,
    refreshed_progress_review_fields,
    stale_employer_attendee_emails,
    with_progress_review_employer,
    build_graph_event_payload,
    graph_organizer_mailbox,
    sync_calendar_event_to_graph,
    translate_outlook_event_id,
    moved_outlook_event_id,
    delete_calendar_event_from_graph_detailed,
    delete_calendar_event_from_graph,
)
from .meetings.application.attendance import (  # noqa: F401 - compatibility exports
    _review_instance_confirmed_join_at,
    apply_teams_attendance_status_transition,
)
from .meetings.api.views import (  # noqa: F401 - compatibility exports
    coach_meeting_write_error,
    coach_timetable_event_artifacts,
    coach_meeting_artifact_content_response,
    coach_timetable_event_summary,
)
from .calendar_booking.application.reserved_events import (  # noqa: F401 - compatibility exports
    cancel_reserved_calendar_event,
    synchronize_reserved_calendar_event,
)
from .reviews.application.definitions import (  # noqa: F401 - compatibility exports
    _coach_review_instance_definition,
    _imported_review_definition,
)
from .timetable.api.event_views import (  # noqa: F401 - compatibility exports
    coach_timetable_event_artifact_content,
    coach_timetable_schedule_event,
    coach_timetable_book_event,
    coach_timetable_event_action,
    coach_session_availability_error,
)


# --------------------------------------------------------------------------
# Curriculum-driven Review instances -- opening a scheduled MCM/Progress
# Review, saving its answers, signing it and completing it. The instance's
# question set/signature rules were resolved by Curriculum
# (curriculum_api.review_instances); this only enforces that a coach may
# reach an instance they are themselves the assigned coach for, exactly the
# same ownership boundary every other coach/timetable endpoint enforces.

from .views_compat import forward_attribute_writes  # noqa: E402 - must run after every definition
from .reviews.api.instance_views import (  # noqa: F401 - compatibility exports
    coach_review_instance_initialize,
    coach_review_instance_local_status,
    coach_review_instance_adopt_booking,
    coach_review_instance_book,
    coach_review_instance_detail,
    coach_review_instance_answers,
    coach_review_instance_progress,
    coach_review_instance_complete,
    coach_review_instance_mark_in_progress_manually,
    coach_review_instance_reopen,
    coach_review_instance_signature,
)

from .reviews.api.views import coach_automatic_review_session

forward_attribute_writes(__name__)
