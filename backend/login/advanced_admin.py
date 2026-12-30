"""The Advanced Admin's explicitly scoped learner review endpoints.

An Aptem ID is admitted only when it is in the imported workbook scope. The
browser never supplies a coach identity or an enrolment ID to widen that scope.

This module is now a compatibility facade. The endpoints and their helpers live
in ``login/learner_review/{domain,infrastructure,api}/`` and are re-exported here,
so ``login/urls.py``, the management commands and the tests keep using
``login.advanced_admin``. ``forward_attribute_writes`` passes a patch on this module
(``_profile_in_scope``, ``_legacy_material_response``, ``connections``...) on to the
moved code. The scope rule and every ``require_access`` gate moved unchanged.
"""
from copy import copy  # noqa: F401 - advanced_admin stays the patch point
from collections import Counter, defaultdict  # noqa: F401 - advanced_admin stays the patch point

import json  # noqa: F401 - advanced_admin stays the patch point
import os  # noqa: F401 - advanced_admin stays the patch point
import sys  # noqa: F401 - advanced_admin stays the patch point
from urllib.parse import quote  # noqa: F401 - advanced_admin stays the patch point
from uuid import UUID  # noqa: F401 - advanced_admin stays the patch point
from zoneinfo import ZoneInfo  # noqa: F401 - advanced_admin stays the patch point

from django.db import DatabaseError, connections  # noqa: F401 - advanced_admin stays the patch point
from django.conf import settings  # noqa: F401 - advanced_admin stays the patch point
from django.http import JsonResponse, QueryDict  # noqa: F401 - advanced_admin stays the patch point
from django.http import HttpResponse, HttpResponseRedirect  # noqa: F401 - advanced_admin stays the patch point
from django.middleware.csrf import get_token  # noqa: F401 - advanced_admin stays the patch point
from django.utils import timezone  # noqa: F401 - advanced_admin stays the patch point
from django.views.decorators.http import require_GET  # noqa: F401 - advanced_admin stays the patch point

from learner_api.constants import ACCESS_ADVANCED_ADMIN  # noqa: F401 - advanced_admin stays the patch point
from learner_api.models import EnrolmentUser, LearnerProfile  # noqa: F401 - advanced_admin stays the patch point
from login.models import AdvancedAdminLearnerScope  # noqa: F401 - advanced_admin stays the patch point
from login.permissions import require_access  # noqa: F401 - advanced_admin stays the patch point
from login.learner_review.domain.review_values import (  # noqa: F401 - advanced_admin stays the patch point
    _admin_marking_submission,
    _json_data,
    _learner_list_sort_key,
    _preview_document,
    _review_day,
    _review_signature_summary,
)
from login.learner_review.infrastructure.learner_scope import (  # noqa: F401 - advanced_admin stays the patch point
    _learner_row,
    _profile_in_scope,
    _scoped_component,
)
from login.learner_review.infrastructure.coaching_source import (  # noqa: F401 - advanced_admin stays the patch point
    _attach_archived_review_ids,
    _coaching_connection_string,
    _scoped_aptem_pdf,
)
from login.learner_review.infrastructure.assignment_evidence import (  # noqa: F401 - advanced_admin stays the patch point
    _ASSIGNMENT_CHECK_SQL,
    _FILE_ASSIGNMENT_EVIDENCE_SQL,
    _MISC_ASSIGNMENT_EVIDENCE_SQL,
    _assignment_evidence,
)
from login.learner_review.api.learner_views import (  # noqa: F401 - advanced_admin stays the patch point
    csrf_token,
    learner_detail,
    learners,
)
from login.learner_review.api.learning_views import (  # noqa: F401 - advanced_admin stays the patch point
    _inline_admin_pdf,
    _legacy_material_response,
    learner_component,
    learner_component_file,
    learner_component_quiz_review,
    learner_cover,
    learner_learning,
    learner_legacy_quiz_review,
    learner_material,
    learner_material_file,
    learner_material_media,
    learner_module_progress,
    learner_wordpress_courses,
)
from login.learner_review.api.attendance_views import (  # noqa: F401 - advanced_admin stays the patch point
    learner_attendance,
    learner_lecture_workspace,
)
from login.learner_review.api.record_views import (  # noqa: F401 - advanced_admin stays the patch point
    learner_compliance,
    learner_compliance_file,
    learner_eligibility,
    learner_eligibility_form,
    learner_enrolment,
    learner_evidence,
    learner_evidence_download,
    learner_inclusion,
    learner_inclusion_report_pdf,
    learner_monthly_logs,
)
from login.learner_review.api.assignment_views import (  # noqa: F401 - advanced_admin stays the patch point
    learner_audit_assignment_document,
    learner_audit_assignment_mark,
    learner_audit_assignment_source_mark,
    learner_audit_assignments,
    learner_legacy_assignment_document,
    learner_legacy_assignments,
    learner_legacy_marking,
    learner_submissions,
)
from login.learner_review.api.coaching_views import (  # noqa: F401 - advanced_admin stays the patch point
    learner_coaching_reviews,
    learner_coaching_session_detail,
    learner_coaching_sessions,
    learner_original_review_pdf,
    learner_quality,
    learner_review_pdf,
    learner_review_pdf_signatures,
    learner_reviews,
)

from .learner_review.facade_forwarding import forward_attribute_writes  # noqa: E402 - must run after every re-export

forward_attribute_writes(__name__, contexts=("learner_review",))
