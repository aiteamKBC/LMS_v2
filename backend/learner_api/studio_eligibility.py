"""Studio release scope over Production's authoritative Weekly/Training Plan reads."""
from zoneinfo import ZoneInfo

from django.core.exceptions import ObjectDoesNotExist
from django.db import DatabaseError
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_GET
from login.permissions import learner_self_or_staff
from old_otjh.service import ServiceError

from . import canonical_learning
from .learning_plan import _effective_plan_ids
from .risk_studio import RISK_MODULES
from .weekly_presentation import STAKEHOLDER_MODULES
from .studio_read_context import studio_read_scope, current_studio_read


@studio_read_scope()
def resolve_eligibility(kind, pk, *, source=None):
    state = current_studio_read()
    key = (kind, pk, id(source))
    if key not in state['eligibility']:
        state['eligibility'][key] = _resolve_eligibility(kind, pk, source=source)
    return dict(state['eligibility'][key])


def _resolve_eligibility(kind, pk, *, source=None):
    from .dashboard_weekly import read_dashboard_weekly, SOURCE_MODELS, WEEKLY_SOURCE_FIELDS
    from coach_api.weekly_learning import assignment_projection

    owner = canonical_learning.require_profile(pk)
    if kind not in ('commercial', 'apprenticeship') or owner['learner_type'] != kind:
        raise ServiceError('Learner not found.', 'not_found', 404)
    if source is None:
        try:
            source = assignment_projection(SOURCE_MODELS[kind].all_learners.only(*WEEKLY_SOURCE_FIELDS)).get(pk=pk)
            source.training_plan = source._weekly_training_plan
            source.learning_plan = source._weekly_learning_plan
        except ObjectDoesNotExist:
            raise ServiceError('Learner not found.', 'not_found', 404)
    # Resolve before applying the release allowlist: an eligible historical or
    # concurrent module must never replace Weekly's own default selection.
    plan = read_dashboard_weekly(source, pk, module_navigation=True, prefer_current=True, include_actions=False,
                                 selection_only=True)
    selected = plan.get('selectedWeek')
    week = next((row for row in plan['weeks'] if selected and row['id'] == selected['weekId']), None)
    mid = str(week['moduleId']) if week else None
    result = {'eligible': False, 'moduleId': None}
    assigned = getattr(source, '_studio_plan_facts', {}).get('assigned_ids')
    if mid is None or mid not in {str(value) for value in (assigned if assigned is not None else _effective_plan_ids(source, {}))}:
        return result
    if mid not in RISK_MODULES | STAKEHOLDER_MODULES:
        return result
    # Weekly retains last/next/history navigation. Studio requires a current
    # delivery window, existing curriculum identity and active module record.
    rows = canonical_learning.query('''SELECT module_catalogue_id,start_date,end_date
        FROM curriculum.modules WHERE module_catalogue_id=%s
          AND deleted_at IS NULL AND NOT coalesce(is_programme_deleted,false)''', [mid])
    today = timezone.localdate(timezone=ZoneInfo('Europe/London')).isoformat()
    if len(rows) != 1 or not rows[0]['start_date'] or not rows[0]['end_date']:
        return result
    if not str(rows[0]['start_date'])[:10] <= today <= str(rows[0]['end_date'])[:10]:
        return result
    return {'eligible': True, 'moduleId': mid}


def require_studio_module(kind, pk, module_id=None, *, source=None):
    eligibility = resolve_eligibility(kind, pk, source=source)
    if not eligibility['eligible']:
        raise ServiceError('Studio is unavailable for your current module. Please use Tab View.', 'studio_ineligible', 403)
    if module_id is not None and str(module_id) != eligibility['moduleId']:
        raise ServiceError('This module is unavailable in your current Studio view.', 'not_found', 404)
    return eligibility['moduleId']


@require_GET
@learner_self_or_staff(kwarg='pk')
def studio_eligibility(request, kind, pk):
    try:
        response = JsonResponse(resolve_eligibility(kind, pk))
    except ServiceError as error:
        response = JsonResponse({'error': str(error), 'code': error.code}, status=error.status)
    except (DatabaseError, ValueError):
        response = JsonResponse({'error': 'Could not verify Studio eligibility. Please try again.'}, status=503)
    response['Cache-Control'] = 'private, no-store'
    return response
