"""Assigned Studio projection of canonical shared Week Points."""
import logging

from django.db import DatabaseError
from django.http import JsonResponse
from django.views.decorators.http import require_GET
from login.permissions import learner_self_or_staff
from login.errors import database_unavailable
from old_otjh.service import ServiceError
from curriculum_api.catalogue.api.web_week_points import read_configurations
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
    rows = canonical_learning.query('''SELECT c.id,c.week_id,c.module_catalogue_id
        FROM "Learner".learner_training_plan_modules pm
        JOIN "Learner".learner_training_plan_weeks pw ON pw.plan_module_id=pm.id
        JOIN "Learner".learner_training_plan_components pc ON pc.plan_week_id=pw.id
          AND pc.retired_at IS NULL
        JOIN curriculum.components c ON c.id=pc.curriculum_component_id
          AND c.week_id=pw.curriculum_week_id AND c.module_catalogue_id=pm.curriculum_module_id
        JOIN curriculum.weeks w ON w.id=c.week_id AND w.module_catalogue_id=c.module_catalogue_id
        JOIN curriculum.modules m ON m.module_catalogue_id=c.module_catalogue_id
        WHERE pm.learner_id=%s AND pm.retired_at IS NULL
          AND lower(btrim(coalesce(c.status,''))) NOT IN ('inactive','archived')
          AND lower(btrim(coalesce(w.status,''))) NOT IN ('inactive','archived')
          AND lower(btrim(coalesce(m.status,''))) NOT IN ('inactive','archived')
        ORDER BY pm.position,pw.position,pc.position,pc.id''',[owner['id']])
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
