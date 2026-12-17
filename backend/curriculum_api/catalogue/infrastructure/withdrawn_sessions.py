"""Retire future unclaimed occurrences when their teaching content is withdrawn."""
from collections import defaultdict
from datetime import datetime
from curriculum_api.catalogue.domain.component_types import normalise_component_type
from curriculum_api.catalogue.domain.component_policy import component_builder_settings
from curriculum_api.catalogue.domain.row_values import authoring_row_is_active
from curriculum_api.catalogue.domain.values import clean_str, parse_int
from curriculum_api.catalogue.infrastructure.database_reads import authoring_table_name, curriculum_in_clause, AUTHORING_MODULES_TABLE
from curriculum_api.catalogue.infrastructure.authoring_storage import update_authoring_rows
from curriculum_api.catalogue.infrastructure.authoring_schema_runtime import MODULE_TEAMS_SHARES_TABLE
from curriculum_api.meetings.infrastructure.session_runtime import live_session_meeting_scope
from curriculum_api.meetings.infrastructure.tracking_runtime import LIVE_SESSION_ATTENDANCE_TABLE
from curriculum_api.meetings.domain.read_contracts import LIVE_SESSION_OCCURRENCES_TABLE, LIVE_SESSION_ARTIFACTS_TABLE, LIVE_SESSIONS_TABLE


def supersede_withdrawn_sessions(module_id, stored_components, saved_components):
    """Retire future bookings removed from teaching, without cancelling invitations.

    Compare the final structure with the pre-save rows. A full save temporarily
    withdraws every component, and a move can change its week or position.
    """
    live = [row for row in saved_components if row['type'] == 'live_session']
    kept_ids = {row['id'] for row in live}
    removed = defaultdict(set)
    for row in stored_components:
        if (row['id'] in kept_ids or normalise_component_type(row.get('type')) != 'live_session'
                or not authoring_row_is_active(row) or clean_str(row.get('library_state')) == 'detached'):
            continue
        settings = component_builder_settings(row)
        series = clean_str(settings.get('teamsLiveSessionId'))
        occurrence = clean_str(settings.get('teamsOccurrenceId'))
        if (series and occurrence and live_session_meeting_scope(settings) == 'main'
                and settings.get('teamsCalendarBinding') not in ('unverified', 'ambiguous', 'missing')):
            removed[series].add(occurrence)
    if not removed:
        return

    # A replacement card may still own the booking. Older cards sometimes
    # carry only a series and session number, so protect those slots as well.
    retained = [component_builder_settings(row) for row in live]
    retained_ids = {clean_str(item.get('teamsOccurrenceId')) for item in retained}
    now = datetime.utcnow()
    for series, ids in removed.items():
        clause, values = curriculum_in_clause('id', sorted(ids - retained_ids))
        if not clause:
            continue
        numbers = {parse_int(item.get('teamsSessionNumber'), 0) for item in retained
                   if clean_str(item.get('teamsLiveSessionId')) == series}
        slots, params = curriculum_in_clause('session_number', sorted(numbers - {0}))
        if slots:
            clause += f' AND NOT ({slots})'
            values.extend(params)
        # Check ownership and evidence in the write itself. Never let a copied
        # component retire another module's occurrence or a shared calendar.
        occurrences = authoring_table_name(LIVE_SESSION_OCCURRENCES_TABLE)
        update_authoring_rows(LIVE_SESSION_OCCURRENCES_TABLE, f"""
            {clause} AND live_session_id = %s AND status = 'scheduled' AND scheduled_start > %s
            AND actual_start IS NULL AND actual_end IS NULL AND participant_count = 0
            AND coalesce(attendance_report_id, '') = ''
            AND NOT EXISTS (SELECT 1 FROM {authoring_table_name(LIVE_SESSION_ATTENDANCE_TABLE)}
                            WHERE occurrence_id = {occurrences}.id)
            AND NOT EXISTS (SELECT 1 FROM {authoring_table_name(LIVE_SESSION_ARTIFACTS_TABLE)}
                            WHERE occurrence_id = {occurrences}.id)
            AND EXISTS (SELECT 1 FROM {authoring_table_name(LIVE_SESSIONS_TABLE)}
                        WHERE id = %s AND module_catalogue_id = %s AND status = 'active'
                          AND lower(trim(provider)) = 'microsoft teams')
            AND NOT EXISTS (SELECT 1 FROM {authoring_table_name(MODULE_TEAMS_SHARES_TABLE)}
                            WHERE source_module_catalogue_id = %s)
            AND NOT EXISTS (SELECT 1 FROM {authoring_table_name(AUTHORING_MODULES_TABLE)}
                            WHERE teams_shared_source_module_id = %s)
        """, [*values, series, now, series, module_id, module_id, module_id],
            {'status': 'superseded', 'updated_at': now})
