"""Exact saved KBC reads and existing live/recorded read adapters.

Source selection is owned by kbc_source; this module exposes no write functions.
source_errors is the explicit error contract used for source-specific failures.
"""
import psycopg
from psycopg.rows import dict_row
from django.db import DatabaseError

from curriculum_api.attendance.infrastructure.kbc_source import (
    NEW_DATABASE, LINKED_TABLE, dict_rows, new_database_cursor, kbc_dsn,
)
from curriculum_api.attendance.domain.kbc_history import (
    RECENT_LECTURE_LIMIT, _session_date, _session_number, _attendance_status,
)

source_errors = (psycopg.Error, DatabaseError)


KBC_RECORD_COLUMNS = '''
    "key"::text AS "recordKey",
    "ID"::text AS "learnerId",
    "date"::text AS "sessionDate",
    coalesce("module", '') AS "moduleName",
    coalesce("lecture_name", '') AS "lectureName",
    "Attendance" AS attendance_value,
    "attendance_status" AS source_status'''


def _live_register(kbc_id=None, kbc_ids=None):
    # Imported here so the KBC reader stays usable without the ORM loaded.
    from curriculum_api.bulk_attendance_live_register import read_live_register_or_warning
    if kbc_ids is None:
        return read_live_register_or_warning(kbc_id)
    return read_live_register_or_warning(kbc_id, kbc_ids=kbc_ids)


def _live_day_learner_ids(session_date):
    from curriculum_api.bulk_attendance_live_register import read_live_day_learner_ids
    return read_live_day_learner_ids(session_date)


def read_kbc_day_learner_ids(dsn, session_date):
    """Membership in a saved day, including real unmarked records."""
    if dsn == NEW_DATABASE:
        with new_database_cursor(read_only=True) as cursor:
            cursor.execute(
                f'''SELECT DISTINCT "ID"::text FROM {LINKED_TABLE}
                    WHERE "date" = %s AND "ID" IS NOT NULL''',
                [session_date],
            )
            return {str(row[0]).strip() for row in cursor.fetchall()}
    with psycopg.connect(dsn, connect_timeout=10) as connection:
        connection.read_only = True
        connection.execute("SET LOCAL statement_timeout = '10s'")
        return {
            str(row[0]).strip()
            for row in connection.execute(
                '''SELECT DISTINCT "ID"::text FROM public.kbc_attendance
                   WHERE "date" = %s AND "ID" IS NOT NULL''',
                [session_date],
            ).fetchall()
        }


def _map_kbc_history_rows(rows):
    records = []
    for row in rows:
        lecture_name = str(row['lectureName'] or '').strip()
        records.append({
            'recordKey': str(row['recordKey'] or '').strip(),
            'learnerId': str(row['learnerId'] or '').strip(),
            'sessionDate': _session_date(row['sessionDate']),
            'moduleName': str(row['moduleName'] or '').strip(),
            'lectureName': lecture_name,
            'sessionNumber': _session_number(lecture_name),
            'attendance': _attendance_status(row['attendance_value'], row['source_status']),
            'source': 'kbc',
        })
    return records


def read_kbc_attendance_history(dsn, learner_id, learner_email=''):
    if dsn == NEW_DATABASE:
        # Same two-step rule as below: by ID, then the email only when no ID matched.
        with new_database_cursor(read_only=True) as cursor:
            cursor.execute(
                f'''SELECT {KBC_RECORD_COLUMNS} FROM {LINKED_TABLE}
                    WHERE "ID"::text = %s ORDER BY "date" DESC NULLS LAST, "key" DESC''',
                [learner_id],
            )
            rows = dict_rows(cursor)
            if rows or not learner_email:
                return _map_kbc_history_rows(rows)
            cursor.execute(
                f'''SELECT {KBC_RECORD_COLUMNS} FROM {LINKED_TABLE}
                    WHERE lower(trim("Email")) = %s ORDER BY "date" DESC NULLS LAST, "key" DESC''',
                [learner_email],
            )
            return _map_kbc_history_rows(dict_rows(cursor))
    # Neon's pooler rejects startup `options`; set the timeout per transaction.
    with psycopg.connect(dsn, row_factory=dict_row, connect_timeout=10) as connection:
        connection.read_only = True
        connection.execute("SET LOCAL statement_timeout = '10s'")
        with connection.cursor() as cursor:
            cursor.execute(
                '''
                SELECT
                    "key"::text AS "recordKey",
                    "ID"::text AS "learnerId",
                    "date"::text AS "sessionDate",
                    coalesce("module", '') AS "moduleName",
                    coalesce("lecture_name", '') AS "lectureName",
                    "Attendance" AS attendance_value,
                    "attendance_status" AS source_status
                FROM public.kbc_attendance
                WHERE "ID"::text = %s
                ORDER BY "date" DESC NULLS LAST, "key" DESC
                ''',
                [learner_id],
            )
            rows = cursor.fetchall()
            if rows or not learner_email:
                return _map_kbc_history_rows(rows)

            # A learner can retain attendance under an older Aptem ID after a
            # directory correction. Use the directory email only as a
            # no-ID-match fallback; the normal path remains ID based.
            cursor.execute(
                '''
                SELECT
                    "key"::text AS "recordKey",
                    "ID"::text AS "learnerId",
                    "date"::text AS "sessionDate",
                    coalesce("module", '') AS "moduleName",
                    coalesce("lecture_name", '') AS "lectureName",
                    "Attendance" AS attendance_value,
                    "attendance_status" AS source_status
                FROM public.kbc_attendance
                WHERE lower(trim("Email")) = %s
                ORDER BY "date" DESC NULLS LAST, "key" DESC
                ''',
                [learner_email],
            )
            return _map_kbc_history_rows(cursor.fetchall())


def read_kbc_month_attendance(dsn, first, following, learner_ids=None):
    """Read saved KBC attendance records for one calendar month."""
    if dsn == NEW_DATABASE:
        return _read_linked_month(first, following, learner_ids)
    with psycopg.connect(dsn, row_factory=dict_row, connect_timeout=10) as connection:
        connection.read_only = True
        connection.execute("SET LOCAL statement_timeout = '10s'")
        # The KBC source has existed with both DATE and timestamp-shaped text
        # values. Compare the calendar-day prefix so either shape follows the
        # same month boundary and remains compatible with the Daily reader.
        where = [
            'substr("date"::text, 1, 10) >= %s',
            'substr("date"::text, 1, 10) < %s',
            '"ID" IS NOT NULL',
        ]
        # Text against text: Postgres has no text >= date operator.
        params = [first.isoformat(), following.isoformat()]
        cleaned_ids = [str(value).strip() for value in (learner_ids or []) if str(value).strip()]
        if cleaned_ids:
            where.append('"ID"::text = ANY(%s)')
            params.append(cleaned_ids)
        with connection.cursor() as cursor:
            cursor.execute(
                f'''SELECT
                        "key"::text AS "recordKey",
                        "ID"::text AS "learnerId",
                        "date"::text AS "sessionDate",
                        coalesce("module", '') AS "moduleName",
                        coalesce("lecture_name", '') AS "lectureName",
                        "Attendance" AS attendance_value,
                        "attendance_status" AS source_status
                    FROM public.kbc_attendance
                    WHERE {' AND '.join(where)}
                    ORDER BY "date", "key"''',
                params,
            )
            records = []
            for row in cursor.fetchall():
                lecture_name = str(row['lectureName'] or '').strip()
                records.append({
                    'recordKey': str(row['recordKey'] or '').strip(),
                    'learnerId': str(row['learnerId'] or '').strip(),
                    'sessionDate': _session_date(row['sessionDate']),
                    'moduleName': str(row['moduleName'] or '').strip(),
                    'lectureName': lecture_name,
                    'sessionNumber': _session_number(lecture_name),
                    'attendance': _attendance_status(row['attendance_value'], row['source_status']),
                    'source': 'kbc',
                })
            return records


def _read_linked_month(first, following, learner_ids=None):
    """read_kbc_month_attendance through the new database's link.

    The linked column is a real DATE, so the month is compared as dates: the
    comparison then runs at the KBC source instead of every row being fetched
    across the link and filtered here.
    """
    where = ['"date" >= %s', '"date" < %s', '"ID" IS NOT NULL']
    params = [first, following]
    cleaned_ids = [str(value).strip() for value in (learner_ids or []) if str(value).strip()]
    if cleaned_ids:
        where.append('"ID"::text = ANY(%s)')
        params.append(cleaned_ids)
    with new_database_cursor(read_only=True) as cursor:
        cursor.execute(
            f'''SELECT {KBC_RECORD_COLUMNS} FROM {LINKED_TABLE}
                WHERE {' AND '.join(where)} ORDER BY "date", "key"''',
            params,
        )
        return _map_kbc_history_rows(dict_rows(cursor))


def _recent_scope(learner_ids):
    """(SQL, params) narrowing a recent read to the requested learners, if any.

    Applied inside the ranked subquery, so the window only ranks those
    learners' rows instead of the whole attendance table.
    """
    if learner_ids is None:
        return '', []
    return ' AND "ID"::text = ANY(%s)', [list(learner_ids)]


def _read_linked_recent(limit, learner_ids=None):
    """read_kbc_recent_attendance through the new database's link."""
    scope_sql, scope_params = _recent_scope(learner_ids)
    with new_database_cursor(read_only=True) as cursor:
        cursor.execute(
            f'''SELECT "recordKey", "learnerId", "sessionDate", "moduleName",
                       "lectureName", attendance_value, source_status
                FROM (
                    SELECT {KBC_RECORD_COLUMNS},
                        dense_rank() OVER (PARTITION BY "ID"::text ORDER BY "date" DESC) AS recent_rank
                    FROM {LINKED_TABLE}
                    WHERE "ID" IS NOT NULL AND "date" IS NOT NULL AND "date" <= CURRENT_DATE{scope_sql}
                ) recent
                WHERE recent_rank <= %s
                ORDER BY "learnerId", "sessionDate", "recordKey"''',
            [*scope_params, limit],
        )
        recent = {}
        for record in _map_kbc_history_rows(dict_rows(cursor)):
            recent.setdefault(record['learnerId'], []).append(record)
        return recent


def read_kbc_recent_attendance(dsn, limit=RECENT_LECTURE_LIMIT, learner_ids=None):
    """Rows from each learner's latest ``limit`` dates, oldest first.

    Unmarked rows are included because they are still real learner attendance
    records. Rank dates rather than individual rows: a day replaced by Live
    can contain many KBC rows. The endpoint takes four records after merging.
    ``learner_ids`` limits the read to those KBC ids; None reads everyone.
    """
    if dsn == NEW_DATABASE:
        return _read_linked_recent(limit, learner_ids)
    scope_sql, scope_params = _recent_scope(learner_ids)
    # Neon's pooler rejects startup `options`; set the timeout per transaction.
    with psycopg.connect(dsn, row_factory=dict_row, connect_timeout=10) as connection:
        connection.read_only = True
        connection.execute("SET LOCAL statement_timeout = '10s'")
        with connection.cursor() as cursor:
            cursor.execute(
                f'''
                SELECT "recordKey", "learnerId", "sessionDate", "moduleName",
                       "lectureName", attendance_value, source_status
                FROM (
                    SELECT
                        "key"::text AS "recordKey",
                        "ID"::text AS "learnerId",
                        "date"::text AS "sessionDate",
                        coalesce("module", '') AS "moduleName",
                        coalesce("lecture_name", '') AS "lectureName",
                        "Attendance" AS attendance_value,
                        "attendance_status" AS source_status,
                        dense_rank() OVER (
                            PARTITION BY "ID"::text
                            ORDER BY "date" DESC
                        ) AS recent_rank
                    FROM public.kbc_attendance
                    WHERE "ID" IS NOT NULL
                      AND "date" IS NOT NULL
                      AND "date" <= CURRENT_DATE{scope_sql}
                ) recent
                WHERE recent_rank <= %s
                ORDER BY "learnerId", "sessionDate", "recordKey"
                ''',
                [*scope_params, limit],
            )
            recent = {}
            for row in cursor.fetchall():
                learner_id = str(row['learnerId'] or '').strip()
                lecture_name = str(row['lectureName'] or '').strip()
                recent.setdefault(learner_id, []).append({
                    'recordKey': str(row['recordKey'] or '').strip(),
                    'learnerId': learner_id,
                    'sessionDate': _session_date(row['sessionDate']),
                    'moduleName': str(row['moduleName'] or '').strip(),
                    'lectureName': lecture_name,
                    'sessionNumber': _session_number(lecture_name),
                    'attendance': _attendance_status(row['attendance_value'], row['source_status']),
                    'source': 'kbc',
                })
            return recent


def _recorded_outcomes(records):
    from curriculum_api.attendance.infrastructure.recorded_outcomes import apply_recorded_outcomes
    return apply_recorded_outcomes(records)
