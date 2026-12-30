"""Calendar integrity vocabulary: meeting types, link integrity, membership, health, origins, event types, filters and resolution actions."""
from __future__ import annotations

from datetime import timedelta


MEETING_MAIN = 'main'
MEETING_ADDITIONAL = 'additional'
MEETING_STANDALONE = 'standalone'
INTEGRITY_VERIFIED = 'verified'
INTEGRITY_CONFLICT = 'link_conflict'
INTEGRITY_MISSING = 'missing'
INTEGRITY_REQUIRED = 'verification_required'
INTEGRITY_FAILED = 'verification_failed'
MEMBERSHIP_IN_PLAN = 'in_plan'
MEMBERSHIP_NOT_IN_PLAN = 'not_in_plan'
MEMBERSHIP_CANCELLED = 'manually_cancelled'
HEALTH_HEALTHY = 'healthy'
HEALTH_ATTENTION = 'attention_required'
HEALTH_PENDING = 'verification_pending'
HEALTH_FAILED = 'verification_failed'
# Who started something. Kept apart from the executor: the LMS service account
# executes every Microsoft write, and "System" alone says nothing about why.
ORIGIN_MANUAL = 'manual_user'
ORIGIN_USER_BACKGROUND = 'user_initiated_background'
ORIGIN_SCHEDULED = 'scheduled_automation'
ORIGIN_SYSTEM = 'backend_system'
ORIGIN_UNKNOWN = 'unknown_historical'
# Event types written to the log.
EVENT_RECONCILED = 'calendar_reconciled'
EVENT_MISSING = 'occurrence_missing_detected'
EVENT_VERIFIED = 'verification_succeeded'
EVENT_VERIFY_FAILED = 'verification_failed'
EVENT_REPLACEMENT = 'replacement_created'
EVENT_REPLACEMENT_UNCERTAIN = 'replacement_creation_uncertain'
EVENT_REPLACEMENT_FAILED = 'replacement_creation_failed'
EVENT_REASSOCIATED = 'session_reassociated'
EVENT_INTENTIONAL = 'marked_intentional'
EVENT_KEPT = 'kept_existing'
EVENT_COMPLETED = 'lifecycle_completed'
EVENT_PREMATURE_RUN = 'lifecycle_premature_run_ignored'
EVENT_REOPENED = 'lifecycle_reopened'
RESOLUTION_EVENTS = (EVENT_INTENTIONAL, EVENT_KEPT)
#: A linked run that ended this long before the scheduled start is a confirmed lifecycle error.
PREMATURE_CONFIRMED_GAP = timedelta(hours=12)
#: A status check older than this is shown as stale, never as a fresh check.
STALE_AFTER = timedelta(hours=24)
DEFAULT_PAGE_SIZE = 25
MAX_PAGE_SIZE = 100
FILTERS = ('all', 'main', 'additional', 'standalone', 'link_conflict', 'missing', 'lifecycle', 'audit', 'not_in_plan')
LIFECYCLE_TYPES = (EVENT_COMPLETED, EVENT_PREMATURE_RUN, EVENT_REOPENED)
ACTION_KEEP = 'keep_existing'
ACTION_INTENTIONAL = 'mark_intentional'
ACTION_REASSOCIATE = 'reassociate_main'
ACTION_REPLACE = 'create_replacement'
ACTION_REOPEN = 'reopen_completion'
ACTION_RECHECK = 'recheck_occurrence'
ACTIONS = (ACTION_KEEP, ACTION_INTENTIONAL, ACTION_REASSOCIATE, ACTION_REPLACE, ACTION_REOPEN, ACTION_RECHECK)
ACTION_LABELS = {
    ACTION_KEEP: 'Keep existing arrangement',
    ACTION_INTENTIONAL: 'Mark as intentional separate meeting',
    ACTION_REASSOCIATE: 'Reassociate with the main recurring meeting',
    ACTION_REPLACE: 'Create a replacement meeting',
    ACTION_REOPEN: 'Return session to Scheduled',
    ACTION_RECHECK: 'Re-check Microsoft (read-only)',
}
