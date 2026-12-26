"""Authorized coaching snapshots, background refresh and private media delivery.

The code now lives in ``coach_api/recording_sessions/``: roster_reads
(infrastructure: staff, learners and bookings) and, in the api layer, transport,
roster_views, calendar_views, session_access, session_views and evidence_views.
This module re-exports every name (urls.py and the sibling recordings modules
import from it). Tests patch names on ``coach_api.recordings_api``;
forward_attribute_writes passes those patches on to the moved modules.
"""
import logging
from hashlib import sha256  # noqa: F401 - compatibility exports
import json  # noqa: F401 - compatibility exports
from concurrent.futures import ThreadPoolExecutor  # noqa: F401 - compatibility exports
from datetime import date, datetime, time, timedelta, timezone  # noqa: F401 - compatibility exports
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError  # noqa: F401 - compatibility exports

from django.db import DatabaseError  # noqa: F401 - compatibility exports
from django.db.models import Q, OuterRef, Subquery  # noqa: F401 - compatibility exports
from django.core import signing  # noqa: F401 - compatibility exports
from django.db.models.functions import Lower, Trim  # noqa: F401 - compatibility exports
from django.http import JsonResponse, HttpResponseNotModified, HttpResponse  # noqa: F401 - compatibility exports
from django.views.decorators.http import require_GET  # noqa: F401 - compatibility exports
from django.views.decorators.gzip import gzip_page  # noqa: F401 - compatibility exports
from django.views.decorators.clickjacking import xframe_options_sameorigin  # noqa: F401 - compatibility exports

from learner_api.constants import ACCESS_COACH, ACCESS_CURRICULUM, ACCESS_SUPER_ADMIN  # noqa: F401 - compatibility exports
from learner_api.models import LearnerProfile, StaffUser, EnrolmentUser  # noqa: F401 - compatibility exports
from login.identity import accesses_for_staff  # noqa: F401 - compatibility exports
from login.permissions import require_access  # noqa: F401 - compatibility exports

from coach_api.models import CoachCalendarEvent  # noqa: F401 - compatibility exports
from coach_api.recordings.infrastructure.coach_directory import coaches as _coaches  # noqa: F401 - compatibility exports
from coach_api.recordings_calendar import FAMILIES, cancelled_bookings, compare_coach_calendar, load_coach_calendar, is_lms_cancelled, _instant, _event_instant  # noqa: F401 - compatibility exports
from coach_api.recordings.infrastructure.recordings_media import in_session_window, session_window  # noqa: F401 - compatibility exports
from coach_api.recordings.infrastructure.recordings_cache import recent_calendar  # noqa: F401 - compatibility exports
from coach_api.recordings.domain.recordings_errors import calendar_failure  # noqa: F401 - compatibility exports
from coach_api.recordings.infrastructure.recordings_calendar_media import calendar_context, calendar_key, calendar_reference, read_reference, calendar_record, saved_calendar_attendance, event_context  # noqa: F401 - compatibility exports
from coach_api.recordings_jobs import calendar_snapshots, evidence_jobs, source_summary, source_details, queue_attendance  # noqa: F401 - compatibility exports
from coach_api.recordings.infrastructure.recordings_saved_evidence import empty_evidence  # noqa: F401 - compatibility exports
from coach_api.recordings.infrastructure.recordings_evidence import saved_evidence, check_microsoft_transcript  # noqa: F401 - compatibility exports
from coach_api.recordings.infrastructure.recordings_categories import lecture_occurrences, category  # noqa: F401 - compatibility exports
from coach_api.recordings.infrastructure.recordings_links import occurrence_id  # noqa: F401 - compatibility exports
from coach_api.recording_sessions.infrastructure.roster_reads import (  # noqa: F401 - compatibility exports
    BOOKING_FIELDS,
    _bookings,
    _bookings_many,
    _email,
    _learners,
    _roster_booking,
    _roster_bookings,
    _staff,
)
from coach_api.recording_sessions.api.transport import (  # noqa: F401 - compatibility exports
    _parameters,
    _response,
)
from coach_api.recording_sessions.api.roster_views import (  # noqa: F401 - compatibility exports
    coaching_recordings_learners,
)
from coach_api.recording_sessions.api.calendar_views import (  # noqa: F401 - compatibility exports
    coaching_recordings_calendar,
)
from coach_api.recording_sessions.api.session_access import (  # noqa: F401 - compatibility exports
    _authorised_record,
    _saved_session_evidence,
    _with_saved_evidence,
)
from coach_api.recording_sessions.api.session_views import (  # noqa: F401 - compatibility exports
    coaching_recording_content,
    coaching_recording_session,
)
from coach_api.recording_sessions.api.evidence_views import (  # noqa: F401 - compatibility exports
    coaching_saved_evidence_download,
    coaching_saved_evidence_pdf,
)

log = logging.getLogger("coach_api.recordings_api")


from coach_api.ai_feedback.facade_forwarding import forward_attribute_writes  # noqa: E402 - must run after every re-export

forward_attribute_writes(__name__, contexts=("recording_sessions",))
