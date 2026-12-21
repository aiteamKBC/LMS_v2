"""Connection strings for the KBC attendance and assignment databases.

Moved from audit_api/views.py unchanged.
"""
import os
from psycopg.conninfo import conninfo_to_dict, make_conninfo


DEFAULT_KBC_ATTENDANCE_DATABASE = "AiTeamKBC"
DEFAULT_ASSIGNMENT_DATABASE = "fetching_attendence"


def _kbc_attendance_connection_string():
    connection_string = os.environ.get("KBCDATABASE", "")
    if not connection_string:
        return ""
    database_name = os.environ.get("KBC_ATTENDANCE_DATABASE", DEFAULT_KBC_ATTENDANCE_DATABASE)
    conninfo = conninfo_to_dict(connection_string)
    conninfo["dbname"] = database_name
    return make_conninfo(**conninfo)


def _assignment_connection_string():
    connection_string = (
        os.environ.get("ASSESSMENT_FETCH_DATABASE_URL", "")
        or os.environ.get("FETCHING_ATTENDENCE_DATABASE", "")
    )
    if not connection_string:
        return ""
    conninfo = conninfo_to_dict(connection_string)
    if not conninfo.get("dbname"):
        conninfo["dbname"] = os.environ.get("ASSESSMENT_FETCH_DATABASE", DEFAULT_ASSIGNMENT_DATABASE)
    return make_conninfo(**conninfo)
