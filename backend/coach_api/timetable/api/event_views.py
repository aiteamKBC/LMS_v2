"""Timetable event HTTP endpoints: schedule, book, act on, and read meeting content.

The endpoints now live in their own modules beside this one: ``artifact_views``,
``schedule_views``, ``booking_views`` and ``action_views``, with the shared
availability check in ``session_availability``. This module only re-exports them,
so ``coach_api.views`` and ``reviews/api/review_transcript_pdf.py`` keep importing
from here unchanged. Patches still go through ``coach_api.views``, whose
forwarding (``views_compat``) reaches every coach layer module.
"""

from coach_api.timetable.api.session_availability import (  # noqa: F401 - compatibility exports
    coach_session_availability_error,
)
from coach_api.timetable.api.artifact_views import (  # noqa: F401 - compatibility exports
    coach_timetable_event_artifact_content,
)
from coach_api.timetable.api.schedule_views import (  # noqa: F401 - compatibility exports
    coach_timetable_schedule_event,
)
from coach_api.timetable.api.booking_views import (  # noqa: F401 - compatibility exports
    coach_timetable_book_event,
)
from coach_api.timetable.api.action_views import (  # noqa: F401 - compatibility exports
    coach_timetable_event_action,
)
