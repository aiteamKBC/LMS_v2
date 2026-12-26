"""Read-only API for the normalized ``Last_audit`` LMS mirror.

These endpoints keep the frontend's existing OTJ ledger contract and use
``Last_audit.learners`` as the Aptem-complete learner source. ``learner_id`` is
the optional LMS id; Aptem identity remains available even when it is NULL.

Hours are deliberately conservative: ``mapped_seconds`` is canonical and is
only converted to hours at the JSON boundary.  Until the hours-mapping job has
populated a learner's rows, the response marks hours as unavailable rather than
deriving or inventing them from activity status or video duration.

This module is now a compatibility facade. The endpoints and their helpers live
in ``audit_api/mirror_ledger/{domain,infrastructure,api}/`` and are re-exported
at the end of this file, so ``audit_api/urls.py``, the manual ledger, the
learner and coach callers and the tests keep importing from here.

Four helpers stay defined here: ``_json_list``, ``_has_quiz``, ``_has_reading``
and ``_is_completed``. ``learner_api/test_ksb_ledger_no_db.py`` executes those
exact definitions from this file's text. The moved code imports them from here,
which is why the re-exports come after them and ``mirror_ledger/__init__.py``
loads this module first. ``forward_attribute_writes`` passes a patch on this
module (``_connection``, ``_dict_rows``...) on to the moved code.
"""

import json  # noqa: F401 - last_audit_ledger_views stays the patch point
import re  # noqa: F401 - last_audit_ledger_views stays the patch point
import time  # noqa: F401 - last_audit_ledger_views stays the patch point
from urllib.parse import parse_qs, urlparse  # noqa: F401 - last_audit_ledger_views stays the patch point

from django.db import DatabaseError, connections  # noqa: F401 - last_audit_ledger_views stays the patch point
from django.http import HttpRequest, HttpResponse, JsonResponse  # noqa: F401 - last_audit_ledger_views stays the patch point
from django.views.decorators.http import require_GET  # noqa: F401 - last_audit_ledger_views stays the patch point
from learner_api.aptem_identity import APTEM_IDENTITY_CTES  # noqa: F401 - last_audit_ledger_views stays the patch point

from .db_source import cache_scope, resolve  # noqa: F401 - last_audit_ledger_views stays the patch point
from .learner_exclusions import is_excluded_learner  # noqa: F401 - last_audit_ledger_views stays the patch point


def _json_list(value):
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError):
            return []
        return parsed if isinstance(parsed, list) else []
    return []


def _has_quiz(row):
    return row.get("quiz_id") is not None or bool(_json_list(row.get("quiz_questions")))


def _has_reading(row):
    return bool(
        row.get("reading_iframe_url")
        or row.get("reading_text_body")
        or row.get("reading_type")
    )


def _is_completed(row):
    if str(row.get("status") or "").strip().lower() == "completed":
        return True
    if row.get("video_completed"):
        return True
    if _has_quiz(row):
        quiz_completed = row.get("quiz_passed") is True
        return bool(quiz_completed and (not _has_reading(row) or row.get("reading_viewed")))
    if _has_reading(row):
        return row.get("reading_viewed") is True
    return False


from audit_api.mirror_ledger.domain.ledger_values import (  # noqa: E402,F401 - last_audit_ledger_views stays the patch point
    _MONTH_KEY_RE,
    _activity_category,
    _activity_content_url,
    _activity_ref,
    _as_int,
    _attendance_ref,
    _category,
    _grouped,
    _hours,
    _month_number_map,
    _parse_activity_ref,
    _string_list,
)
from audit_api.mirror_ledger.domain.ledger_payloads import (  # noqa: E402,F401 - last_audit_ledger_views stays the patch point
    _activity_payload,
    _attendance_payload,
    _quiz_attempt_payload,
)
from audit_api.mirror_ledger.domain.attendance_sheet import (  # noqa: E402,F401 - last_audit_ledger_views stays the patch point
    _attendance_sheet_payload,
    _session_key,
)
from audit_api.mirror_ledger.infrastructure.mirror_tables import (  # noqa: E402,F401 - last_audit_ledger_views stays the patch point
    ACTIVITIES,
    ACTIVITY_ACTUAL_HOURS,
    ACTIVITY_PLANNED_HOURS,
    ACTIVITY_RESULTS,
    CONNECTION_ALIAS,
    GROUPS,
    GROUP_LEARNERS,
    LEARNERS,
    LEARNER_ATTENDANCE,
    _COHORT_CACHE_TTL_SECONDS,
    _OTJH_COLS,
    _OTJH_JOIN,
    _cohort_cache,
    _connection,
    _dict_rows,
    _duration_min_sql,
)
from audit_api.mirror_ledger.api.health_views import (  # noqa: E402,F401 - last_audit_ledger_views stays the patch point
    health,
)
from audit_api.mirror_ledger.api.cohort_views import (  # noqa: E402,F401 - last_audit_ledger_views stays the patch point
    cohort,
)
from audit_api.mirror_ledger.api.activity_views import (  # noqa: E402,F401 - last_audit_ledger_views stays the patch point
    activities,
    activity,
    quiz_attempt,
)
from audit_api.mirror_ledger.api.attendance_views import (  # noqa: E402,F401 - last_audit_ledger_views stays the patch point
    attendance_sheet,
)

from .views_compat import forward_attribute_writes  # noqa: E402 - must run after every re-export

forward_attribute_writes(__name__, contexts=("mirror_ledger",))
