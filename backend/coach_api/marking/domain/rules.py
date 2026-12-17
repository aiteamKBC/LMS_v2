"""Marking queue rules: kinds of work, overdue window, feedback length, default owner. Pure data."""


DEFAULT_MARKING_OWNER_ID = 6452


# Delivery learners have completed the delivery step and are waiting for the
# invitation that moves them to the stored Active status. Coach-facing pages
# should keep them in the same working caseload while that hand-off is pending.
MARKING_OVERDUE_DAYS = 7


#: Ceiling on coach feedback. Generous rather than tight: the stored column is
#: unbounded text, and the AI-assisted draft alone runs to 6000-7500 characters
#: before the coach edits it. Mirrored by the SPA's own counter.
MARKING_FEEDBACK_MAX_LENGTH = 20000


#: The two values the queue's ``kind`` parameter accepts.
MARKING_KINDS = ("assignment", "reflection")
