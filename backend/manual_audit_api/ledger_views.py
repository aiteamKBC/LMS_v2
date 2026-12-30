"""Read-only API for the normalized ``Manual_audit`` LMS mirror.

These endpoints keep the frontend's existing OTJ ledger contract and use
``Manual_audit.learners`` as the Aptem-complete learner source. ``learner_id`` is
the optional LMS id; Aptem identity remains available even when it is NULL.

Hours are deliberately conservative: ``mapped_seconds`` is canonical and is
only converted to hours at the JSON boundary.  Until the hours-mapping job has
populated a learner's rows, the response marks hours as unavailable rather than
deriving or inventing them from activity status or video duration.

This module is now a compatibility facade over ``manual_audit_api/ledger/``
(domain, infrastructure and api layers). Every moved name is re-exported here so
``urls.py`` and the tests keep working unchanged.
"""

from manual_audit_api.ledger.infrastructure.ledger_tables import (  # noqa: F401 - views stays the patch point
    ACTIVITIES,
    ACTIVITY_ACTUAL_HOURS,
    ACTIVITY_PLANNED_HOURS,
    ACTIVITY_RESULTS,
    CONNECTION_ALIAS,
    GROUPS,
    GROUP_LEARNERS,
    LEARNERS,
    LEARNER_ATTENDANCE,
    _OTJH_COLS,
    _OTJH_JOIN,
    _connection,
    _dict_rows,
    _overlay_touched_ids,
)
from manual_audit_api.ledger.domain.value_parsing import (  # noqa: F401 - views stays the patch point
    _as_int,
    _hours,
    _json_list,
    _string_list,
)
from manual_audit_api.ledger.domain.activity_values import (  # noqa: F401 - views stays the patch point
    _activity_category,
    _activity_content_url,
    _activity_payload,
    _activity_ref,
    _attendance_payload,
    _attendance_ref,
    _attendance_sheet_payload,
    _category,
    _grouped,
    _has_quiz,
    _has_reading,
    _is_completed,
    _merge_title_key,
    _parse_activity_ref,
    _quiz_attempt_payload,
    _session_key,
    merge_reading_quiz_rows,
)
from manual_audit_api.ledger.api.ledger_views import (  # noqa: F401 - views stays the patch point
    activities,
    activity,
    attendance_sheet,
    cohort,
    health,
    quiz_attempt,
)

from .views_compat import forward_attribute_writes  # noqa: E402 - must run after every definition

forward_attribute_writes(__name__, contexts=("ledger",))
