"""Opt-in Teams intelligence for an owned Aptem review overlay.

GET reads local state only. POST can start an eligible scheduled local review
from verified meeting evidence. After submission it may refresh evidence only;
it never changes answers, signatures, or the Aptem source.

The code now lives in ``coach_api/review_intelligence/``: review_association,
intelligence_payload, check_session_views and intelligence_views (api) and
session_evidence (application). This module re-exports every name. Tests patch
names on ``coach_api.migrated_intelligence_views``; forward_attribute_writes
passes those patches on to the moved modules.
"""
import hashlib  # noqa: F401 - compatibility exports
import json  # noqa: F401 - compatibility exports

from django.conf import settings  # noqa: F401 - compatibility exports
from django.db import transaction  # noqa: F401 - compatibility exports
from django.http import JsonResponse  # noqa: F401 - compatibility exports
from django.utils import timezone  # noqa: F401 - compatibility exports
from django.views.decorators.http import require_GET, require_POST  # noqa: F401 - compatibility exports

from coach_api.auth import coach_access_required  # noqa: F401 - compatibility exports
from coach_api.migrated_completion_views import _coach_review  # noqa: F401 - compatibility exports
from coach_api.models import CoachCalendarEvent, ImportedReviewInstance  # noqa: F401 - compatibility exports
from coach_api.migrated_reviews import SCHEDULED_WORK_STATUSES, meeting_summary_field  # noqa: F401 - compatibility exports
from coach_api.migrated_summary_binding import answer_version, binding_state, populate_answer, preserve_original  # noqa: F401 - compatibility exports
from coach_api.migrated_summary_generation import apply_suggestion, generation_status, summary_binding_response  # noqa: F401 - compatibility exports
from coach_api.migrated_summary_errors import summary_generation_error  # noqa: F401 - compatibility exports
from coach_api.migrated_template_sync import active_answers, snapshot_fingerprint  # noqa: F401 - compatibility exports
from coach_api.reviews.infrastructure.migrated_session_scope import (booking_window, has_verified_meeting_evidence,  # noqa: F401 - compatibility exports
                                     instant,
                                     report_window, scope_snapshot, session_provenance,
                                     stored_transcript_selection, summary_matches_session)
from coach_api.reviews.infrastructure.migrated_summary_attempts import claim, owns, release, SummaryInProgress  # noqa: F401 - compatibility exports
from coach_api.attendance.infrastructure.bound_actual_session import BoundSessionConflict, bound_session  # noqa: F401 - compatibility exports
from coach_api.meetings.api.meeting_summary_context import build_review_context, context_fingerprint, request_answers  # noqa: F401 - compatibility exports
from coach_api.reviews.application.review_resources import (  # noqa: F401 - old public path
    _resource_state, _saved_generation_context, _snapshot_for_booking, stamp_review_resources,
)
from coach_api.reviews.infrastructure.review_graph_resources import (  # noqa: F401 - old public path
    _graph_target_failure, _transcript_collection, fetch_verified_review_resources,
)
from coach_api.review_intelligence.api.review_association import (  # noqa: F401 - compatibility exports
    _association,
    _check_basis,
    _check_writable,
    _checked_lock,
)
from coach_api.review_intelligence.api.intelligence_payload import (  # noqa: F401 - compatibility exports
    _meeting_end,
    _response,
    _summary,
)
from coach_api.review_intelligence.application.session_evidence import (  # noqa: F401 - compatibility exports
    _single_call_ended,
    _transcript_basis,
)
from coach_api.review_intelligence.api.check_session_views import (  # noqa: F401 - compatibility exports
    migrated_review_check_session,
)
from coach_api.review_intelligence.api.intelligence_views import (  # noqa: F401 - compatibility exports
    migrated_review_intelligence,
    migrated_review_summary,
)


from coach_api.ai_feedback.facade_forwarding import forward_attribute_writes  # noqa: E402 - must run after every re-export

forward_attribute_writes(__name__, contexts=("review_intelligence",))
