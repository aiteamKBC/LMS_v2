"""Stored coach meeting snapshots, transcripts and summaries.

The code now lives in focused modules beside this one:
snapshot_tables (whether the snapshot tables exist), stored_snapshot_reads
(the latest stored snapshot), stored_transcripts (stored transcripts and the
transcript a summary uses), stored_summaries (the saved meeting summary) and
snapshot_persistence (saving a snapshot). This module re-exports them, so
existing imports keep working; coach_api.views stays the patch point.
"""

from coach_api.meetings.infrastructure.snapshot_tables import (  # noqa: F401 - compatibility exports
    coach_meeting_artifact_transcript_columns_ready,
    coach_meeting_snapshot_tables_ready,
    coach_meeting_summaries_table_ready,
)
from coach_api.meetings.infrastructure.stored_snapshot_reads import (  # noqa: F401 - compatibility exports
    stored_coach_meeting_snapshot,
)
from coach_api.meetings.infrastructure.stored_transcripts import (  # noqa: F401 - compatibility exports
    coach_meeting_transcript_selection,
    native_review_summary_transcript_ids,
    stored_coach_meeting_transcript,
    stored_coach_meeting_transcript_for_summary,
)
from coach_api.meetings.infrastructure.stored_summaries import (  # noqa: F401 - compatibility exports
    stored_coach_meeting_summary,
)
from coach_api.meetings.infrastructure.snapshot_persistence import (  # noqa: F401 - compatibility exports
    persist_coach_meeting_snapshots,
)

