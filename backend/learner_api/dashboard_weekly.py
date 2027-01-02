"""Student Weekly contract backed by the canonical Coach Weekly reader.

No dashboard aggregates or write-on-read learner-detail repair paths are used.
"""
from types import SimpleNamespace

from django.db import DatabaseError
from django.http import JsonResponse
from django.views.decorators.http import require_GET
from login.permissions import learner_self_or_staff
from old_otjh.service import ServiceError

from coach_api.weekly_learning import assignment_projection, read_weekly_learning
from .response_cache import cached_learner_read, ttl_seconds
from . import canonical_learning, journal_sources
from .identity import learner_profile_for_source
from .learner_detail import SOURCE_MODELS
from .projection_performance import measure_projection
from .weekly_learning import _weekly_component
from .learner_detail import _resolve_from_master, _apply_programme_assignment_template
from .submission_visibility import VISIBLE_SUBMISSION_SQL
from .weekly_read_cache import weekly_read_scope
from old_otjh.repository import request_read_scope
from .studio_read_context import studio_dashboard_read, current_studio_read

WEEKLY_SOURCE_FIELDS = ('id', 'aptem_id', 'learner_type', 'username', 'email', 'programme', 'cohort', 'group')


def recorded_ksbs(owner, component_ids):
    """Display existing learner activity links without awarding KSB progress."""
    if not component_ids:
        return {}
    from .progress_cache import value
    sql = f'''SELECT DISTINCT
        coalesce(nullif(p.curriculum_component_ref,''),nullif(p.component_ref,'')) AS component_id,
        upper(btrim(k.ksb_code)) AS code
        FROM "Learner".learner_progress_entries p
        JOIN "Learner".learner_progress_ksbs k ON k.progress_id=p.id
        WHERE p.learner_id=%s AND p.deleted_at IS NULL
          AND coalesce(nullif(p.curriculum_component_ref,''),nullif(p.component_ref,''))=ANY(%s)
          AND nullif(btrim(k.ksb_code),'') IS NOT NULL AND {canonical_learning._ksb_not_excluded('k')}
        ORDER BY component_id,code'''
    alias = canonical_learning.repository._query_alias.get() or canonical_learning.repository.DB
    records = value(sql, [alias, list(component_ids)], owner['id'],
                    lambda: canonical_learning.query(sql, [owner['id'], component_ids]))
    result = {}
    for row in records:
        result.setdefault(row['component_id'], []).append(row['code'])
    return result


def reflection_ksbs(owner, component_ids):
    """Saved learner choices, separate from authored mappings and achievement."""
    if not component_ids:
        return {}
    records = canonical_learning.query(f'''SELECT activity_id, status, ksb_codes
        FROM "Learner".learning_reflection_submissions AS submission
        WHERE learner_id=%s AND learner_kind=%s AND activity_id=ANY(%s)
          AND {VISIBLE_SUBMISSION_SQL}
        ORDER BY activity_id, status, submitted_at, id''',
        [str(owner['enrolment_id']), owner['learner_type'], component_ids])
    grouped = {}
    for row in records:
        # Keep topic drafts/pending reviews distinct from accepted work.
        codes = canonical_learning.decoded(row['ksb_codes'], [])
        if not isinstance(codes, list):
            continue
        selected = {code.strip() for code in codes if isinstance(code, str) and code.strip()}
        if selected:
            grouped.setdefault(row['activity_id'], {}).setdefault(row['status'], set()).update(selected)
    return {cid: [{'status': status, 'codes': sorted(codes)} for status, codes in groups.items()]
            for cid, groups in grouped.items()}


def slot_id(module_id, slot):
    return f"{'reading' if slot.get('type') == 'reading-week' else 'slot'}:{module_id}:{slot['slotNumber']}"


def _selection(week_id, module_id):
    if week_id is None:
        return None
    # Preserve the Student cache/routing IDs while Coach uses module:slot IDs.
    try:
        parts = week_id.split(':')
        prefix, mid, slot = parts if len(parts) == 3 else ('slot', *parts)
        if prefix not in {'slot', 'reading'} or not slot.isdigit() or int(slot) < 1 or mid != module_id:
            raise ValueError
    except ValueError:
        raise ServiceError('Week not found.', 'not_found', 404)
    return f'{mid}:{int(slot)}'


@studio_dashboard_read
@weekly_read_scope()
@request_read_scope()
def read_dashboard_weekly(source, pk, *, week_id=None, module_id=None, module_navigation=False, prefer_current=True,
                          home_projection=False, physical_week_id=None, include_actions=True, studio_kind=None,
                          selection_only=False):
    owner = canonical_learning.require_profile(pk)
    if home_projection and studio_kind is not None and owner['learner_type'] != studio_kind:
        raise ServiceError('Learner not found.', 'not_found', 404)
    profile = learner_profile_for_source(source, pk, heal=False, fields=('id', 'enrolment_id'))
    if profile is None or profile.pk != owner['id'] or profile.enrolment_id != pk:
        raise ServiceError('The consolidated learner identity needs review.', 'identity_review_required', 409)
    source._canonical_profile = owner
    source._case_file_profile = profile
    studio = current_studio_read()
    plan_key = (owner['learner_type'], pk, id(source))
    if selection_only:
        from coach_api.weekly_learning import PreparedStudioWeek
        if plan_key not in studio['plans']:
            studio['plans'][plan_key] = PreparedStudioWeek(SimpleNamespace(source=source, profile=profile))
        return studio['plans'][plan_key].navigation
    if home_projection:
        from .studio_eligibility import require_studio_module
        module_id = require_studio_module(owner['learner_type'], pk, module_id, source=source)
        # The current module was resolved independently of URL parameters.
        # Explicit week selection must not switch to another current module.
        prefer_current = False
    selection = _selection(week_id, module_id)
    try:
        prepared = studio['plans'].get(plan_key) if home_projection and studio else None
        if physical_week_id is not None:
            rail = prepared.navigation if prepared is not None else read_weekly_learning(SimpleNamespace(source=source, profile=profile),
                module_id=module_id, include_weeks=True, include_actions=False,
                module_navigation=True, prefer_current=False)
            matches = [week for week in rail['weeks'] if str(week.get('weekId')) == str(physical_week_id)
                       and str(week['moduleId']) == str(module_id)]
            if len(matches) != 1:
                raise LookupError('Week not found in this learner plan.')
            week_id = matches[0]['id']
            selection = _selection(week_id, module_id)
        payload = prepared.read(selection) if prepared is not None else read_weekly_learning(SimpleNamespace(source=source, profile=profile), selection,
                                      module_id=module_id, include_weeks=home_projection or week_id is None, include_actions=include_actions,
                                      **({'module_navigation': True, 'prefer_current': prefer_current}
                                         if module_navigation and (home_projection or week_id is None) else {}))
    except LookupError:
        raise ServiceError('Week not found.', 'not_found', 404)
    selected = payload['selectedWeek']
    navigation = next((week for week in payload['weeks'] if selected and week['id'] == selected['weekId']), None)
    if week_id is not None and (navigation is None or slot_id(navigation['moduleId'], {
            'type': navigation['kind'], 'slotNumber': navigation['slotNumber']}) != week_id
            and navigation['id'] != week_id):
        raise ServiceError('Week not found.', 'not_found', 404)
    if include_actions and selected and selected['activities']:
        # Eligibility and routing remain the Student resolver's responsibility.
        # Only the selected authored week and its saved KSB links are read;
        # no attempt bodies or separate progress/schedule payload cross the wire.
        _, _, components = _resolve_from_master([], [], [],
            assigned_modules=[{'moduleId': navigation['moduleId']}], strict=True, compact=True,
            live_session_ids=home_projection, week_ids=[str(navigation['weekId'])],
            resolved_metadata=getattr(source, '_weekly_resolved_metadata', None), routing_only=True)
        components = _apply_programme_assignment_template(components, source.programme)
        from .live_session_access import annotate_access
        components = annotate_access(source, components, **({'include_identity': True} if home_projection else {}))
        routing = {str(row['componentId']): {**_weekly_component(row),
            **({'_studioLiveSession': row['_studioLiveSession']} if home_projection and row.get('_studioLiveSession') else {})}
            for row in components}
        activity_ids = [str(activity['id']) for activity in selected['activities']]
        selections = reflection_ksbs(owner, activity_ids)
        recorded = recorded_ksbs(owner, activity_ids)
        for activity in selected['activities']:
            row = routing.get(str(activity['id']))
            if row is None:
                raise ServiceError('Activity routing could not be resolved.', 'invalid_week', 503)
            activity.update({key: row.get(key) for key in (
                'contentAvailable', 'videoUrl', 'sessionDate', 'sessionDateTimeUtc', 'teamsLiveSessionId', 'liveSessionAccess') if key in row})
            if home_projection and row.get('_studioLiveSession'):
                activity.setdefault('studio', {})['liveSession'] = row['_studioLiveSession']
            activity['reflectionKsbs'] = selections.get(str(activity['id']), [])
            activity['recordedKsbCodes'] = recorded.get(str(activity['id']), [])
    if home_projection and selected and navigation:
        from .studio_scope import add_week_presentation
        add_week_presentation(payload, navigation)
    if home_projection:
        payload['modules'] = [row for row in payload['modules'] if str(row['id']) == module_id]
        payload['weeks'] = [row for row in payload['weeks'] if str(row['moduleId']) == module_id]
    return payload


@learner_self_or_staff(kwarg='pk')
@require_GET
@journal_sources.learner_journal_view
@cached_learner_read('dashboard-weekly', default_ttl=30,
    ttl=lambda request: 0 if request.path.startswith('/learner_api/studio/') else ttl_seconds(30))
def dashboard_weekly(request, kind, pk, week_id=None, home_projection=False):
    if home_projection:
        week_id = request.GET.get('weekId') or None
    model = SOURCE_MODELS.get(kind)
    if model is None:
        return JsonResponse({'error': 'Unknown learner kind.'}, status=404)
    try:
        with measure_projection('dashboard-week-detail' if week_id else 'dashboard-weekly', kind=kind, learner_id=pk):
            source = assignment_projection(model.all_learners.only(*WEEKLY_SOURCE_FIELDS)).get(pk=pk)
            source.training_plan = source._weekly_training_plan
            source.learning_plan = source._weekly_learning_plan
            payload = read_dashboard_weekly(source, pk, week_id=week_id, module_id=request.GET.get('moduleId'),
                **({'home_projection': True, 'studio_kind': kind} if home_projection else {}),
                **({'module_navigation': True, 'prefer_current': request.GET.get('preferCurrent') != '0'}
                   if home_projection or (request.GET.get('navigation') == 'module' and week_id is None) else {}))
            response = JsonResponse(payload)
    except model.DoesNotExist:
        return JsonResponse({'error': 'Learner not found.'}, status=404)
    except ServiceError as error:
        return JsonResponse({'error': str(error)}, status=error.status)
    except (DatabaseError, ValueError):
        return JsonResponse({'error': 'Could not load your weekly plan. Please try again.'}, status=503)
    response['Cache-Control'] = 'private, no-store'
    return response
