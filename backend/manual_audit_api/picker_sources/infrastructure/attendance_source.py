"""Connections to the live KBC attendance table (AiTeamKBC public.kbc_attendance)."""
import os
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from django.db import connections


# The MAIN attendance table lives in the AiTeamKBC database reached through
# the KBCDATABASE connection string (same convention as audit_api/coach_api:
# the DSN's dbname is overridden because the env var points at the server).
_KBC_ATTENDANCE_DATABASE = "AiTeamKBC"


def _kbc_attendance_dsn():
    connection_string = os.environ.get("KBCDATABASE", "")
    if not connection_string:
        return ""
    conninfo = conninfo_to_dict(connection_string)
    conninfo["dbname"] = os.environ.get("KBC_ATTENDANCE_DATABASE", _KBC_ATTENDANCE_DATABASE)
    return make_conninfo(**conninfo)


# The attendance sheet/sessions pickers read the SAME live table through the
# dedicated pooled Django alias (KBC_ATTENDANCE_DATABASE_URL in settings) —
# module strings match the Manual_audit mirror, so session refs stay stable.
ATTENDANCE_CONN = "kbc_attendance"


def _attendance_cursor():
    if ATTENDANCE_CONN not in connections.databases:
        raise KeyError(
            "KBC_ATTENDANCE_DATABASE_URL is not configured — the live attendance source is unavailable."
        )
    return connections[ATTENDANCE_CONN].cursor()
