"""Read a learner's imported reviews, occurrences, instances and calendar rows and build
the read-only Aptem review reconciliation preview.
"""
from __future__ import annotations

from coach_api.models import CoachCalendarEvent
from collections import Counter
from datetime import datetime
from zoneinfo import ZoneInfo

import curriculum_api.review_management.application.learner_occurrences as review_application_learner_occurrences
import curriculum_api.review_management.domain.instance_rules as review_domain_instance_rules
import curriculum_api.review_management.infrastructure.instance_rows as review_infrastructure_instance_rows
import curriculum_api.review_management.infrastructure.type_rows as review_infrastructure_type_rows
from coach_api.aptem_reconciliation.application.review_classification import (
    classify_aptem_review_preview,
)
from coach_api.aptem_reconciliation.application.reconciliation_codes import MCM, PR
from curriculum_api import schema_gate
from django.conf import settings
from django.db import connections


def build_aptem_review_reconciliation_preview(learner, owner_email, *, today=None):
    """Read current sources for one already-authorized Aptem learner."""
    from coach_api.caseload.infrastructure.profiles import fetch_source_schedule_rows
    from coach_api.reviews.infrastructure.templates import resolve_curriculum_programme_id
    from coach_api.shared.infrastructure.databases import get_learner_db_alias
    from coach_api.timetable.application.review_events import (
        resolve_review_anchor_date,
        resolve_schedule_window,
    )

    if schema_gate.runtime_bootstrap_allowed():
        raise RuntimeError("Read-only preview requires provisioned Curriculum schema.")
    today = today or datetime.now(ZoneInfo(settings.TIME_ZONE)).date()
    programme_id = resolve_curriculum_programme_id(
        getattr(learner, "programme_id", None) or getattr(learner, "programme", None)
    )
    commercial, enrolment = fetch_source_schedule_rows([learner])
    anchor, reason = resolve_review_anchor_date(learner.id, commercial, enrolment)
    window_start, window_end = resolve_schedule_window(learner.id, commercial, enrolment, learner)
    missing_reason = reason
    if not programme_id:
        missing_reason = missing_reason or "missing_curriculum_programme"
    if not window_start:
        missing_reason = missing_reason or "missing_window_start"
    elif not window_end:
        missing_reason = missing_reason or "missing_window_end"
    elif window_end <= window_start:
        missing_reason = missing_reason or "invalid_schedule_window"

    templates = []
    occurrences = []
    template_family_counts = Counter()
    if programme_id:
        all_templates = review_application_learner_occurrences.list_enabled_review_templates(programme_id)
        type_index = review_infrastructure_type_rows.review_type_index()
        scope = {"cohort_id": getattr(learner, "cohort_id", None),
                 "cohort": getattr(learner, "cohort", None),
                 "group_id": getattr(learner, "group_id", None),
                 "group": getattr(learner, "group_name", None)}
        status = getattr(learner, "programme_status", None) or getattr(learner, "status", None)
        templates = [row for row in all_templates if
                     (type_index.get(row.get("review_type_id")) or {}).get("code") in {PR, MCM}
                     and review_application_learner_occurrences.review_applies_to_placement(row, scope)
                     and review_domain_instance_rules.learner_is_eligible(row, status)]
        template_family_counts.update(
            (type_index.get(row.get("review_type_id")) or {}).get("code") for row in templates
        )
        if not templates:
            missing_reason = missing_reason or "no_applicable_native_review_template"
        if anchor and window_start and window_end and window_end > window_start and templates:
            occurrences = review_application_learner_occurrences.resolve_programme_review_occurrences(
                programme_id, learner.id, status, anchor,
                anchor, max(today, window_end),
                template_cache={programme_id: all_templates}, learner_scope=scope,
            )

    with connections[get_learner_db_alias()].cursor() as cursor:
        cursor.execute('''
            SELECT id, learner_id, aptem_review_id, review_name, review_type,
                   reviewer_name, learner_name, planned_scheduled_date,
                   completed_date, status, review_data, extraction_status, last_error
            FROM "Learner".reviews
            WHERE learner_id = %s AND NULLIF(BTRIM(aptem_review_id), '') IS NOT NULL
            ORDER BY COALESCE(completed_date, planned_scheduled_date), id
        ''', [learner.id])
        columns = [col[0] for col in cursor.description]
        imported_rows = [dict(zip(columns, row)) for row in cursor.fetchall()]
    native_rows = review_infrastructure_instance_rows.list_review_instances_for_learner(learner.id)
    calendar_rows = list(CoachCalendarEvent.objects.filter(learner_profile_id=learner.id))
    return classify_aptem_review_preview(
        learner=learner, imported_rows=imported_rows, occurrences=occurrences,
        native_rows=native_rows, calendar_rows=calendar_rows,
        templates=templates, programme_id=programme_id, anchor=anchor,
        missing_reason=missing_reason, owner_email=owner_email, today=today,
        template_family_counts=template_family_counts, window_start=window_start,
    )
