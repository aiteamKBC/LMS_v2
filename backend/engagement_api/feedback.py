"""Reusable feedback-form HTTP API.

The route happens to be mounted by engagement_api, while form validation,
assignment and response ownership are kept independent from any frontend page.
General-form structural edits are locked after use. Live Sessions Feedback templates use
immutable versions so future lectures can use edits without changing history.

This module is now a compatibility facade over ``engagement_api/feedback_forms/``
(domain, application, infrastructure and api layers). Every moved name is
re-exported here so ``urls.py``, the other feedback flows and the tests keep
working unchanged. The imports below stay too: tests patch them on this module
and ``forward_attribute_writes`` passes each patch on to the moved code.
"""
from __future__ import annotations

from copy import deepcopy  # noqa: F401 - views stays the patch point
from io import BytesIO  # noqa: F401 - views stays the patch point
import logging
import re  # noqa: F401 - views stays the patch point
from pathlib import PurePath  # noqa: F401 - views stays the patch point
import uuid  # noqa: F401 - views stays the patch point

from azure.core.exceptions import AzureError, ResourceExistsError  # noqa: F401 - views stays the patch point
from azure.storage.blob import ContentSettings  # noqa: F401 - views stays the patch point
from django.conf import settings  # noqa: F401 - views stays the patch point
from django.core.validators import validate_email  # noqa: F401 - views stays the patch point
from django.core.exceptions import ValidationError  # noqa: F401 - views stays the patch point
from django.db import DatabaseError, IntegrityError, ProgrammingError, connection, connections, transaction  # noqa: F401 - views stays the patch point
from time import perf_counter  # noqa: F401 - views stays the patch point
from django.db.models import F, FilteredRelation, Prefetch, Q  # noqa: F401 - views stays the patch point
from django.http import HttpResponse, JsonResponse  # noqa: F401 - views stays the patch point
from django.utils import timezone  # noqa: F401 - views stays the patch point
from django.utils.dateparse import parse_date, parse_datetime  # noqa: F401 - views stays the patch point
from django.middleware.csrf import get_token  # noqa: F401 - views stays the patch point

from learner_api.models import EnrolmentUser  # noqa: F401 - views stays the patch point
from learner_api.placement_links import with_placements  # noqa: F401 - views stays the patch point
from learner_api import support_tickets  # noqa: F401 - views stays the patch point
from login.identity import account_for_subject  # noqa: F401 - views stays the patch point
from learner_api import evidence_storage  # noqa: F401 - views stays the patch point
from learner_api.profile_photo import normalize_photo  # noqa: F401 - views stays the patch point

from .helpers import json_body, json_error  # noqa: F401 - views stays the patch point
from .assignment_notices import queue_general_assignment  # noqa: F401 - views stays the patch point
from .feedback_delivery import QR_SCHEDULE_SOURCE, ensure_delivery_questions, lecture_after_form_creation  # noqa: F401 - views stays the patch point
from .feedback_analytics import lecture_analytics_options, question_analytics  # noqa: F401 - views stays the patch point
from .feedback_scoring import IMPORTANCE_WEIGHTS, analytics_settings, answer_score, score_classification, validate_analytics_settings  # noqa: F401 - views stays the patch point
from .feedback_question_overrides import effective_question_ids  # noqa: F401 - views stays the patch point
from .feedback_question_links import validate_question_link  # noqa: F401 - views stays the patch point
from .module_feedback import MODULE_FORM_TYPES, assigned_active_module_ids, module_delivery_accessible, sync_module_feedback  # noqa: F401 - views stays the patch point
from .sync_throttle import run_sync  # noqa: F401 - views stays the patch point
from .review_feedback import ALL_REVIEW_FORM_TYPES, EMPLOYER_REVIEW_FORM_TYPE, sync_review_feedback  # noqa: F401 - views stays the patch point
from .quality_tickets import quality_ticket_id as _quality_ticket_id  # noqa: F401 - views stays the patch point
from .quality_tickets import is_test_form as _quality_is_test_form, respondent_is_learner as _quality_respondent_is_learner  # noqa: F401 - views stays the patch point
from learner_api.constants import ACCESS_CURRICULUM as _ACCESS_CURRICULUM  # noqa: F401 - views stays the patch point
from login.permissions import require_access as _require_access  # noqa: F401 - views stays the patch point
from .form_reporting import form_report_counts  # noqa: F401 - views stays the patch point
from .models import (  # noqa: F401 - views stays the patch point
    EventRsvpRecipient, FeedbackAnswer, FeedbackAssignment, FeedbackAssignmentNotice, FeedbackDelivery, FeedbackDeliveryRecipient,
    FeedbackDeliveryQuestionOverride,
    FeedbackEventCampaign, FeedbackEventRecipient, FeedbackForm, FeedbackQuestion, FeedbackResponse,
    FeedbackReviewDelivery, FeedbackEmployerReviewDelivery, FeedbackSection, FeedbackUpload,
)
from .permissions import (  # noqa: F401 - views stays the patch point
    actor_name, learner_identity, learner_read_scope, require_learner_identity,
    require_self_or_staff, require_staff,
)

from engagement_api.feedback_forms.domain.form_rules import (  # noqa: F401 - views stays the patch point
    CHOICE_TYPES,
    CurriculumScopeUnavailable,
    EMPTY_ANSWERS,
    FORM_TYPES,
    QUALITY_DASHBOARD_HIDDEN_FORM_TITLE_PATTERN,
    QUESTION_TYPES,
    SECTION_ICONS,
    VERSIONED_FORM_TYPES,
    _module_scope_conflict,
)
from engagement_api.feedback_forms.domain.value_parsing import (  # noqa: F401 - views stays the patch point
    _clean,
    _curriculum_scope_changed,
    _dt,
    _iso,
    _same_identifier,
)
from engagement_api.feedback_forms.domain.structure_rules import (  # noqa: F401 - views stays the patch point
    _answer_empty,
    _valid_answer,
    _validated_sections,
)
from engagement_api.feedback_forms.domain.record_payloads import (  # noqa: F401 - views stays the patch point
    _invitation_email_status,
    _question_dict,
    _recipient_lecture_summaries,
    _recipient_source_summaries,
    _response_activity,
    _response_assigned_at,
    _section_dict,
    assignment_dict,
)
from engagement_api.feedback_forms.infrastructure.form_store import (  # noqa: F401 - views stays the patch point
    _form_has_history,
    _forms_queryset,
    _post_lecture_publish_conflict,
    _replace_structure,
    _review_publish_conflict,
    _validate_published_scoring,
)
from engagement_api.feedback_forms.infrastructure.form_payloads import (  # noqa: F401 - views stays the patch point
    _assigned_count,
    _form_version_dict,
    form_dict,
)
from engagement_api.feedback_forms.infrastructure.curriculum_scope import (  # noqa: F401 - views stays the patch point
    CURRICULUM_SCOPE_SQL,
    _curriculum_scope_options,
)
from engagement_api.feedback_forms.infrastructure.response_reads import (  # noqa: F401 - views stays the patch point
    _feedback_response_score,
    _response_dict,
    _response_review_coaches,
    _selected_delivery_question_ids,
)
from engagement_api.feedback_forms.infrastructure.recipient_rows import (  # noqa: F401 - views stays the patch point
    _add_assignment_email_status,
    _form_recipient_rows,
)
from engagement_api.feedback_forms.infrastructure.learner_context import (  # noqa: F401 - views stays the patch point
    _assignment_for,
    _learner_feedback_context,
    _module_recipient_open_for_write,
    _sync_review_feedback_deliveries,
)
from engagement_api.feedback_forms.application.form_metadata import (  # noqa: F401 - views stays the patch point
    _apply_curriculum_scope,
    _apply_metadata,
)
from engagement_api.feedback_forms.application.quality_tickets import (  # noqa: F401 - views stays the patch point
    ensure_quality_ticket_for_response,
    quality_ticket_classification,
)
from engagement_api.feedback_forms.application.owned_responses import (  # noqa: F401 - views stays the patch point
    save_owned_response,
    upload_owned_photo,
)
from engagement_api.feedback_forms.api.access import (  # noqa: F401 - views stays the patch point
    _learner_feedback_disabled,
    _learner_feedback_disabled_response,
    _learner_feedback_lecture_only,
    csrf_token,
)
from engagement_api.feedback_forms.api.form_views import (  # noqa: F401 - views stays the patch point
    curriculum_scope_options,
    form_assignments,
    form_detail,
    form_duplicate,
    form_status,
    form_versions,
    forms_collection,
    learner_options,
)
from engagement_api.feedback_forms.api.response_views import (  # noqa: F401 - views stays the patch point
    response_detail,
    response_quality_ticket,
    responses_collection,
)
from engagement_api.feedback_forms.api.analytics_views import (  # noqa: F401 - views stays the patch point
    analytics,
    insights_dashboard,
    question_analytics_detail,
)
from engagement_api.feedback_forms.api.recipient_views import (  # noqa: F401 - views stays the patch point
    form_recipients,
)
from engagement_api.feedback_forms.api.learner_views import (  # noqa: F401 - views stays the patch point
    feedback_upload_content,
    learner_form_detail,
    learner_forms,
    learner_photo_upload,
    learner_response_save,
)

logger = logging.getLogger(__name__)

from .views_compat import forward_attribute_writes  # noqa: E402 - must run after every definition

forward_attribute_writes(__name__, contexts=("feedback_forms",))
