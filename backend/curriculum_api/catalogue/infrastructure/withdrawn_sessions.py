"""Retire future bookings a structure save removed from teaching.

Ported from main (42ab96cf3). The occurrence becomes ``superseded``: it drops
out of teaching dates and counts, but the invitation is never cancelled and the
row stays visible to the archive and calendar checks. Only Cancel cancels.
"""
from collections import defaultdict
from datetime import datetime

from curriculum_api.catalogue.domain.component_policy import component_builder_settings
from curriculum_api.catalogue.domain.component_types import normalise_component_type
from curriculum_api.catalogue.domain.row_values import authoring_row_is_active
from curriculum_api.catalogue.domain.values import clean_str, parse_int

LIBRARY_STATE_DETACHED = 'detached'


def is_library_row(row):
    """True when this week/component is detached and held for reuse."""
    return clean_str((row or {}).get('library_state')) == LIBRARY_STATE_DETACHED


def supersede_withdrawn_sessions(module_id, stored_components, saved_components):
    """Retire future bookings removed from teaching, without cancelling invitations.

    Compare the final structure with the pre-save rows. A full save temporarily
    withdraws every component, and a move can change its week or position.
    """
    from curriculum_api.catalogue.infrastructure.authoring_schema_runtime import MODULE_TEAMS_SHARES_TABLE
    from curriculum_api.catalogue.infrastructure.authoring_storage import update_authoring_rows
    from curriculum_api.catalogue.infrastructure.database_reads import (
        AUTHORING_MODULES_TABLE, authoring_table_name, curriculum_in_clause)
    from curriculum_api.meetings.domain.read_contracts import (
        LIVE_SESSIONS_TABLE, LIVE_SESSION_ARTIFACTS_TABLE, LIVE_SESSION_OCCURRENCES_TABLE)
    from curriculum_api.meetings.infrastructure.session_runtime import live_session_meeting_scope
    from curriculum_api.meetings.infrastructure.tracking_runtime import LIVE_SESSION_ATTENDANCE_TABLE

    live = [row for row in saved_components if row['type'] == 'live_session']
    kept_ids = {row['id'] for row in live}
    removed = defaultdict(set)
    for row in stored_components:
        if (row['id'] in kept_ids or normalise_component_type(row.get('type')) != 'live_session'
                or not authoring_row_is_active(row) or is_library_row(row)):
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
