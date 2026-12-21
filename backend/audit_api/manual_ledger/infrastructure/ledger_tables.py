"""Manual ledger tables and their DDL, and the row insert SQL.

Moved from audit_api/manual_ledger_views.py unchanged.
"""
from django.db import DatabaseError


MANUAL_ROWS = '"Learner"."learner_journal_rows"'
MANUAL_DOCS = '"Learner"."manual_activity_documents"'
READING_QUIZ_PAIRS = '"curriculum"."source_reading_quiz_pairs"'
GROUP_ACTIVITIES = '"Last_audit"."group_activities"'


# The schema DDL is idempotent but costs six server round trips; running it
# once per process keeps every manual endpoint fast on the remote database.

def _ensure_manual_tables(cursor):
    """The migrated journal is provisioned centrally; reads never create it."""
    cursor.execute("SELECT to_regclass(%s),to_regclass(%s),to_regclass(%s)",
                   [MANUAL_ROWS, MANUAL_DOCS, READING_QUIZ_PAIRS])
    if not all(cursor.fetchone()):
        raise DatabaseError('The learner journal tables are not available.')


ROW_VALUES_PLACEHOLDER = "(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
INSERT_ROW_PREFIX = f"""
    INSERT INTO {MANUAL_ROWS} (
        aptem_id, learner_id, month, category, source_ref,
        group_id, activity_id, title, activity_date, activity_time,
        planned_hours, actual_hours, timestamp_label,
        completion_note, accepted, created_by
    ) VALUES """
INSERT_ROW_SQL = INSERT_ROW_PREFIX + ROW_VALUES_PLACEHOLDER


def _insert_params(aptem_id, learner_id, values, created_by):
    return [
        aptem_id, learner_id, values["month"], values["category"],
        values["source_ref"], values["group_id"], values["activity_id"],
        values["title"], values["activity_date"], values.get("activity_time"),
        values["planned_hours"], values["actual_hours"],
        values["timestamp_label"], values["completion_note"],
        values["accepted"], created_by,
    ]
