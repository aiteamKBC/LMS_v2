"""Concrete meetings meeting option composition bindings.

Owns HTTP/decorator and runtime capability composition. Application operations,
domain policies, SQL and transaction behavior remain in their existing owners.
Public signatures and response contracts are unchanged.

The definitions live in curriculum_api.meetings.application.meeting_option_composition;
this module re-exports the same objects for existing api consumers."""
from curriculum_api.meetings.application.meeting_option_composition import (
    TEAMS_LOBBY_VALUES,
    DEFAULT_TEAMS_LOBBY_BYPASS,
    teams_online_meeting_from_join_url,
    teams_expanded_instances,
    apply_teams_occurrence_shifts,
    reschedule_single_live_session_occurrence,
    apply_teams_meeting_options,
    teams_standalone_occurrence_meeting,
    refresh_standalone_occurrence_options,
)

__all__ = [
    'TEAMS_LOBBY_VALUES',
    'DEFAULT_TEAMS_LOBBY_BYPASS',
    'teams_online_meeting_from_join_url',
    'teams_expanded_instances',
    'apply_teams_occurrence_shifts',
    'reschedule_single_live_session_occurrence',
    'apply_teams_meeting_options',
    'teams_standalone_occurrence_meeting',
    'refresh_standalone_occurrence_options',
]
