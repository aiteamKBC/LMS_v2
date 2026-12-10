"""A small readiness response without building the learner activity history."""
from django.db import DatabaseError
from django.http import JsonResponse
from curriculum_api.catalogue.api.responses import json_error
from curriculum_api.catalogue.infrastructure.cache_runtime import curriculum_read_scope
from curriculum_api.catalogue.infrastructure.catalogue_resolution import authoring_scope_data, scope_placement_lineage
from curriculum_api.directory.api.roster_composition import assigned_learners_for_scope
from curriculum_api.ksb_coverage import build_coverage
from curriculum_api.progress_errors import LearnerProgressUnavailable
from curriculum_api.reporting.api.source_queries import required_ksbs_for_request
from curriculum_api.reporting.domain.hours_values import scope_authored_plan
from curriculum_api.reporting.domain.programme_readiness import programme_readiness
from curriculum_api.reporting.domain.planned_content import active_planned_content
from curriculum_api.reporting.infrastructure.accepted_hours_runtime import learners_with_accepted_hours
from curriculum_api.reporting.infrastructure.assigned_plan_runtime import learner_plans_for_scope
from curriculum_api.reporting.infrastructure.source_catalogue_runtime import mappings_with_inferred_sources
from curriculum_api.reporting.infrastructure.source_runtime import learner_progress_ksb_totals
from curriculum_api.schema_gate import SchemaNotProvisioned


def programme_readiness_response(request, programme_id):
    # No server cache: assignments/hours are written outside the curriculum epoch.
    # Read only the narrow authoring columns; never build activity/reflection/evidence lists.
    try:
        with curriculum_read_scope(targeted_child_reads=True):
            lineage = scope_placement_lineage('programme', programme_id)
            if not lineage.get('found'):
                return json_error('Programme not found.', status=404)
            modules, weeks, components, mappings = authoring_scope_data('programme', programme_id)
            modules, weeks, components, mappings = active_planned_content(modules, weeks, components, mappings)
            required = required_ksbs_for_request(request, modules, 'programme', programme_id)
            mappings = mappings_with_inferred_sources(mappings, modules)
            coverage = build_coverage(required, mappings, modules, weeks, components, include_mapping_only=False)
            learners = assigned_learners_for_scope('programme', programme_id, '', lineage=lineage, strict=True)
            learners = learners_with_accepted_hours(learners)
            plan = scope_authored_plan(modules, components, coverage['items'])
            plans = learner_plans_for_scope(plan, learners)
            codes = sorted({code for entry in plans.values() for code in (entry.get('ksbWeights') or {})})
            progress = learner_progress_ksb_totals([row['id'] for row in learners], codes, compact=True)
            return JsonResponse(programme_readiness(programme_id, learners, plans, progress, has_ksb_source=bool(required)))
    except (DatabaseError, SchemaNotProvisioned, LearnerProgressUnavailable):
        return json_error('Programme readiness could not be read. Please retry; no progress figures are inferred.', status=503)
