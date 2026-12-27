"""Learner profile reads for a coach's caseload and their Aptem schedule source rows.

The code now lives in ``coach_api/profile_reads/infrastructure/``: ``source_rows``
(the Created_users source row behind each profile), ``source_enrichment`` (source
row, contract, plan and retake choices attached to a profile), ``caseload_reads``
(one coach's caseload reads) and ``roster_reads`` (every learner, for engagement
analytics). This module re-exports them and keeps every import it had, because tests
replace them here with ``mock.patch.object(profiles, ...)``; ``forward_attribute_writes``
carries such a write to the moved code, so this module stays the one patch point.
"""

from coach_api.withdrawn_visibility import is_withdrawn_programme_status  # noqa: F401 - compatibility exports
from coach_api.attendance.domain.metrics import ATTENDANCE_INCLUDED_STATUSES  # noqa: F401 - compatibility exports
from coach_api.caseload.domain.learner_rows import profile_prefers_apprenticeship_source  # noqa: F401 - compatibility exports
from coach_api.caseload.domain.status import get_lms_row_program_status  # noqa: F401 - compatibility exports
from coach_api.caseload.domain.status import normalize_program_status  # noqa: F401 - compatibility exports
from coach_api.directory.infrastructure.staff import coach_staff_display_name  # noqa: F401 - compatibility exports
from coach_api.shared.domain.values import clean_text  # noqa: F401 - compatibility exports
from coach_api.shared.domain.values import normalize_email  # noqa: F401 - compatibility exports
from coach_api.shared.infrastructure.databases import get_learner_db_alias  # noqa: F401 - compatibility exports
from coach_api.shared.infrastructure.log import logger  # noqa: F401 - compatibility exports
from django.db import DatabaseError  # noqa: F401 - compatibility exports
from django.db import connections  # noqa: F401 - compatibility exports
from django.db.models import Prefetch  # noqa: F401 - compatibility exports
from django.db.models.functions import Lower  # noqa: F401 - compatibility exports
from django.db.models.functions import Trim  # noqa: F401 - compatibility exports
from learner_api.dashboard_metrics import load_contracts_bulk  # noqa: F401 - compatibility exports
from learner_api.models import CommercialUser  # noqa: F401 - compatibility exports
from learner_api.models import EnrolmentUser  # noqa: F401 - compatibility exports
from learner_api.models import LearnerProfile  # noqa: F401 - compatibility exports
from learner_api.models import LearnerProgressKsb  # noqa: F401 - compatibility exports
from learner_api.models import LearnerTrainingPlanComponent  # noqa: F401 - compatibility exports
from learner_api.models import LearnerTrainingPlanModule  # noqa: F401 - compatibility exports
from learner_api.models import LearnerTrainingPlanWeek  # noqa: F401 - compatibility exports
from learner_api.models import learner_activity_events_relation_exists  # noqa: F401 - compatibility exports
from types import SimpleNamespace  # noqa: F401 - compatibility exports

from coach_api.profile_reads.infrastructure.source_rows import (  # noqa: F401 - compatibility exports
    CASELOAD_SOURCE_SKIPPED_FIELDS,
    caseload_source_fields,
    fetch_source_schedule_rows,
    resolve_caseload_source_row,
    learner_calendar_source_identity,
    build_learner_profile_map,
)
from coach_api.profile_reads.infrastructure.source_enrichment import (  # noqa: F401 - compatibility exports
    caseload_plan_prefetches,
    install_caseload_retake_time_choices,
    attach_caseload_source_rows,
)
from coach_api.profile_reads.infrastructure.caseload_reads import (  # noqa: F401 - compatibility exports
    fetch_caseload_learner_profiles,
    fetch_caseload_learner_profiles_by_ids,
    fetch_caseload_dashboard_profiles,
    fetch_caseload_timetable_profiles,
    fetch_caseload_learner_ids,
    fetch_case_file_shell,
    fetch_attendance_caseload_rows,
    fetch_owner_active_learner_profiles,
    fetch_owner_name,
)
from coach_api.profile_reads.infrastructure.roster_reads import (  # noqa: F401 - compatibility exports
    fetch_all_learner_profiles,
    _all_learner_profile_prefetches,
    all_learner_profile_keys,
    iter_learner_profile_batches,
)

from coach_api.ai_feedback.facade_forwarding import forward_attribute_writes  # noqa: E402 - must run after every re-export

forward_attribute_writes(__name__, contexts=("profile_reads",))
