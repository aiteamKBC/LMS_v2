"""Build the timetable's generated, catch-up and booked events.

The code now lives in focused modules beside this one:
timetable_layout (event keys, time slots, summary counts, generated schedule
dates and priority), event_people (learner identity and the Progress Review
employer contact), catchup_events (catch-up and coach-booked sessions),
generated_event (one generated review occurrence), booked_events (a session
the learner booked) and calendar_overlay (a stored record laid over a base
event). This module re-exports them, so existing imports keep working;
coach_api.views stays the patch point.
"""

from coach_api.timetable.application.timetable_layout import (  # noqa: F401 - compatibility exports
    assign_timetable_slots,
    build_timetable_event_key,
    build_timetable_summary,
    generated_event_priority,
    iterate_generated_schedule_dates,
)
from coach_api.timetable.application.event_people import (  # noqa: F401 - compatibility exports
    learner_detail_identity,
    learner_employer_attendee,
)
from coach_api.timetable.application.catchup_events import (  # noqa: F401 - compatibility exports
    build_catchup_calendar_event,
    build_catchup_note_lines,
    build_catchup_scheduler_events,
    build_catchup_template_event,
)
from coach_api.timetable.application.generated_event import (  # noqa: F401 - compatibility exports
    build_generated_calendar_event,
)
from coach_api.timetable.application.booked_events import (  # noqa: F401 - compatibility exports
    build_booked_calendar_event,
)
from coach_api.timetable.application.calendar_overlay import (  # noqa: F401 - compatibility exports
    event_note_lines,
    overlay_calendar_record,
)
