"""Assigned Studio projection of canonical shared Week Points."""
import logging

from django.db import DatabaseError
from django.http import JsonResponse
from django.views.decorators.http import require_GET
from login.permissions import learner_self_or_staff
from login.errors import database_unavailable
from old_otjh.service import ServiceError
from curriculum_api.web_week_points import read_configurations
from .web_week_points import project_points
from . import canonical_learning
from .studio_read_context import studio_read_scope
from .weekly_read_cache import weekly_read_scope
from old_otjh.repository import request_read_scope

logger = logging.getLogger(__name__)


@studio_read_scope()
@weekly_read_scope()
@request_read_scope()
def learner_points(kind, pk):
    owner = canonical_learning.require_profile(pk)
    if kind not in ('commercial','apprenticeship') or owner['learner_type'] != kind:
        raise ServiceError('Learner not found.','not_found',404)
    from .learner_detail import SOURCE_MODELS, _resolve_from_master
    from .dashboard_weekly import WEEKLY_SOURCE_FIELDS
    from coach_api.weekly_learning import assignment_projection
    source = assignment_projection(SOURCE_MODELS[kind].all_learners.only(*WEEKLY_SOURCE_FIELDS)).filter(pk=pk).first()
    if source is None:
        raise ServiceError('Learner not found.', 'not_found', 404)
    source.training_plan = source._weekly_training_plan
    source.learning_plan = source._weekly_learning_plan
    from .studio_eligibility import require_studio_module
    module_id = require_studio_module(kind, pk, source=source)
    _, _, components = _resolve_from_master([], [], [],
        assigned_modules=[{'moduleId': module_id}], strict=True, compact=True,
        live_session_ids=False, routing_only=True, compact_content=True, include_presentation=False,
        resolved_metadata=getattr(source, '_studio_plan_facts', None))
    rows = [{'id': c['componentId'], 'week_id': c['weekId'], 'module_catalogue_id': c['moduleId']}
            for c in components if c.get('componentId') and c.get('weekId') and str(c.get('moduleId')) == module_id]
    weeks = {r['week_id'] for r in rows}
    configurations = read_configurations(weeks)
    return project_points([(r['id'],r['week_id'],r['module_catalogue_id']) for r in rows], configurations)


@require_GET
@learner_self_or_staff(kwarg='pk')
def studio_points(request,kind,pk):
    try:
        response = JsonResponse(learner_points(kind,pk))
    except ServiceError as exc:
        response = JsonResponse({'error':str(exc)},status=exc.status)
    except DatabaseError as exc:
        response = database_unavailable(
            'studio_points', exc,
            message='Studio Points could not be loaded. Assigned activities remain available.',
            logger=logger, area='Studio Points', status=503,
        )
    response['Cache-Control'] = 'private, no-store'
    return response
