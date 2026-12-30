"""Categories, month rules, the ledger end month, session hours and completion notes of the manual ledger; no I/O.

Moved from audit_api/manual_ledger_views.py unchanged.
"""
import re


# The four retrievable categories map onto Last_audit.activities.activity_type
# (attendance comes from learner_attendance instead); assignment is typed by
# hand and has no source table at all.
SOURCE_CATEGORIES = {"video", "audio", "reading+quiz"}
CATEGORIES = SOURCE_CATEGORIES | {"attendance", "assignment"}
MONTH_RE = re.compile(r"^\d{4}-\d{2}$")
# The ledger closes at August 2026: every learner's month list runs from their
# first planned month up to (and including) this month, and no manual rows can
# be filed after it.
LEDGER_END_MONTH = "2026-08"
# Every register session counts as one fixed 2.5-hour block; attending awards
# the same 2.5 hours as actual time, an absence keeps the plan but awards none.
ATTENDANCE_SESSION_HOURS = 2.5
ROW_COLUMNS = (
    "id, aptem_id, learner_id, month, category, source_ref, group_id, "
    "activity_id, title, activity_date, activity_time, planned_hours, "
    "actual_hours, timestamp_label, completion_note, accepted, created_by, "
    "updated_by, created_at, updated_at"
)
PATCHABLE_FIELDS = {
    "title", "activity_date", "month", "planned_hours", "actual_hours",
    "timestamp_label", "accepted",
}
# Awarding actual hours to an LMS activity the learner never finished marks it
# complete: the audit team evidenced the learning even though the LMS flag
# never flipped.  Clearing those hours puts the row back.  The swap is scoped
# to this ONE pair of notes, so a genuine LMS "completed", an Aptem
# assignment's own status word and attendance rows (NULL) are never rewritten.
LMS_INCOMPLETE_NOTE = "not_completed"
HOURS_COMPLETION_NOTE = "completed_by_hours"
