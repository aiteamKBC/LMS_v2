"""Read-only Dashboard tab projections; no activation or snapshot repair calls."""
from collections import defaultdict
import logging

from django.db import DatabaseError, connections
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_GET
from login.permissions import learner_self_or_staff
from old_otjh.service import ServiceError

from .response_cache import cached_learner_read
from . import canonical_learning as canonical
from .journal_sources import learner_journal_view
from .projection_performance import measure_projection
from .monthly_log_sources import number
from .hour_review_status import review_hour_totals
from .weekly_read_cache import weekly_read_scope
from old_otjh.repository import request_read_scope

log = logging.getLogger(__name__)


def monthly_hours(owner, records, targets, *, signed_months=(), current_month=None, attendance=()):
    """The monthly-log chart's rules without documents, signatures or locks.

    Allocations retain reporting month and seconds, including split entries.
    The original monthly-log summary includes closed months and the open month.
    """
    current = current_month or timezone.localdate().strftime('%Y-%m')
    from learner_api.monthly_actuals import monthly_snapshot
    saved = monthly_snapshot(owner, targets=targets)
    if saved is not None:
        empty = dict(actual_hours=0, not_accepted_hours=0, submitted_hours=0.0, verification_hours=0.0)
        months = []
        for month in sorted(set(saved['months']) | set(signed_months)):
            if month > current:
                continue
            values = saved['months'].get(month, empty)
            months.append({'month': month, **{key: values[key] for key in empty},
                           'training_plan_target': targets.get(month)})
        return {'learner': {'planned_end_date': owner.get('end_date')}, 'months': months,
                'training_plan_totals': dict(saved['training_plan_totals'])}
    months = defaultdict(lambda: {'actual_hours': 0, 'not_accepted_hours': 0})
    for record in records:
        for entry in canonical.allocations(record):
            month = entry.get('reporting_month')
            if not month or month > current:
                continue
            value = number(entry.get('actual_seconds')) / 3600
            item = months[month]
            if canonical.counts_as_actual(entry):
                item['actual_hours'] += value
            if entry.get('accepted') is not True:
                item['not_accepted_hours'] += value
    for month in {*targets, *signed_months}:
        if month <= current:
            months[month]
    attendance_hours = 0
    from learner_api.attendance_otjh import additional_rows
    for entry in additional_rows(records, attendance):
        month = entry.get('reporting_month')
        if entry.get('accepted') is True and month and month <= current:
            value = number(entry.get('actual_hours'))
            months[month]['actual_hours'] += value
            attendance_hours += value
    review = review_hour_totals(records, canonical.allocations)
    totals = canonical.metrics_from_records(records, targets)['otjh']
    return {'learner': {'planned_end_date': owner.get('end_date')},
            'months': [{'month': month, **value,
                       **review.get(month, {'submitted_hours': 0.0, 'verification_hours': 0.0}),
                       'training_plan_target': targets.get(month)}
                       for month, value in sorted(months.items())],
            'training_plan_totals': {
                'accepted_hours': (totals.get('completed_actual', totals.get('actual')) + attendance_hours
                                   if totals.get('completed_actual', totals.get('actual')) is not None else None),
                'planned_hours': totals['planned']}}


def learning_projection(source, owner, records, *, compact_content=False, monthly_assignments=False, progress=None,
                        required_activities=False, include_activity_dates=True,
                        monthly_month=None, active_module_ids=None):
    from .weekly_learning import build_learning_content_summary
    from .student_activity_access import student_activity_available
    from .student_activity_data import summarize_activities
    from .builder_activity_dates import read_builder_activity_dates, read_schedule_components
    from .student_activity import builder_subject_links

    monthly_context = getattr(source, '_monthly_learning_context', None)
    resolved_metadata = monthly_context.get('metadata') if monthly_context else None
    from .learning_plan import _effective_plan_ids, request_preset_cache
    ids = (monthly_context['ids'] if monthly_context is not None
           else _effective_plan_ids(source, request_preset_cache(source)))
    dates = None
    component_modules = {}
    selected_component_ids = None
    active_modules = set(active_module_ids or [])
    if monthly_month and resolved_metadata is not None:
        schedule_ids = list(active_modules) if active_module_ids is not None else ids
        with connections['enrolment'].cursor() as cur:
            schedule_components = read_schedule_components(cur, schedule_ids) if schedule_ids else []
            resolved_metadata['schedule_components'] = schedule_components
            dates = read_builder_activity_dates(
                cur, schedule_ids, components=schedule_components,
                resolved_metadata=resolved_metadata,
            ) if schedule_ids else {}
        source._dashboard_activity_dates = (set(schedule_ids), dates)
        component_modules = {
            str(row[0]): str(row[1]) for row in schedule_components
        }
        active_modules.update(
            component_modules.get(str(component_id))
            for component_id, placement in dates.items()
            if str(placement.get('date') or '').startswith(monthly_month)
        )
        for module_id, row in resolved_metadata.get('schedule_modules', {}).items():
            start = str(row.get('start_date') or '')[:7]
            end = str(row.get('end_date') or '')[:7]
            if start and start <= monthly_month <= (end or monthly_month):
                active_modules.add(str(module_id))
        active_modules.discard(None)
    options = {'compact_content': True} if compact_content else {}
    if progress is not None:
        options['progress'] = progress
    if resolved_metadata is not None:
        options.update(resolved_metadata=resolved_metadata, monthly_content=True,
                       schedule_metadata=monthly_month is not None,
                       standalone_quizzes=monthly_month is None,
                       retained_quizzes=monthly_month is None)
    assigned_modules = ([
        entry for entry in (getattr(source, '_canonical_training_plan', None) or [
            {'moduleId': module_id} for module_id in ids
        ])
        if str(entry.get('moduleId') or '') in active_modules
    ] if monthly_month is not None else None)
    weekly = build_learning_content_summary(source, source.pk, learning_summary=True,
        **({'assigned_modules': assigned_modules} if assigned_modules is not None else {}), **options)
    if monthly_month is not None:
        schedule_components = resolved_metadata.get('schedule_components', [])
        selected_component_ids = [row[0] for row in schedule_components]
        selected = set(selected_component_ids)
        weekly['components'] = [
            item for item in weekly.get('components', [])
            if item.get('componentId') in selected
        ]
        weekly['retiredQuizComponents'] = [
            item for item in weekly.get('retiredQuizComponents', [])
            if item.get('componentId') in selected
        ]
    detail = {key: weekly.get(key, []) for key in (
        'modules', 'components', 'retiredQuizComponents', 'quizAttempts', 'videoProgress', 'componentProgress')}
    # Catalogue membership is intentional: a recorded-only projection changes
    # the denominator for imported learners. Evidence bodies stay in Postgres.
    activity = canonical.source_subjects(source.pk, summarize_activities, owner=owner, records=records, include_totals=False) \
        if student_activity_available(source.aptem_id) else None
    if activity is not None:
        activity = {key: activity.get(key) for key in ('subjects', 'activities', 'progress_basis', 'activity_sources')}
        activity['subjects'] = [{key: item[key] for key in (
            'id', 'name', 'module_id', 'catalogue_count', 'accepted_hours') if key in item}
            for item in activity['subjects']]
        activity['activities'] = [{key: item[key] for key in (
            'activity_id', 'group_id', 'group_name', 'activity', 'category', 'completed', 'position',
            'date', 'month', 'week_start', 'week_end', 'date_needs_review', 'date_source',
            'section_title', 'source_activity_id', 'catalogue_kind', 'best_score_percent',
            'quiz_score', 'quiz_maximum_score', *(('planned',) if monthly_assignments else ()),
            *(('planned', 'planned_hours_mapped') if required_activities else ())) if key in item}
            for item in activity['activities']]
    refs = [f'current:{module_id}' for module_id in ids]
    refs.extend(f"current:{item['moduleId']}" for item in detail['components'] if item.get('moduleId'))
    with connections['enrolment'].cursor() as cur:
        builder = builder_subject_links(cur, source, refs)
        cached_dates = getattr(source, '_dashboard_activity_dates', None)
        if not include_activity_dates and not required_activities:
            # Counts use catalogue identities and completion, never deadlines.
            # Do not cache this empty map: a later scheduled read still needs dates.
            dates = {}
        elif cached_dates is not None and cached_dates[0] in (set(ids), set(active_modules)):
            dates = cached_dates[1]
        else:
            dates = read_builder_activity_dates(
                cur, ids, resolved_metadata=resolved_metadata,
            )
            # Monthly's future-month fallback reads the same module set's dates.
            source._dashboard_activity_dates = (set(ids), dates)
    module_dates = defaultdict(list)
    if resolved_metadata is not None:
        component_modules = component_modules or {
            str(row[0]): str(row[1])
            for row in resolved_metadata.get('schedule_components', [])
        }
        for component_id, placement in (dates or {}).items():
            value = str(placement.get('date') or '')
            module_id = component_modules.get(str(component_id))
            if module_id and value:
                module_dates[module_id].append(value)
    metadata = {'covers': {}, 'activity_dates': dates,
                'module_activity_dates': dict(module_dates),
                'current_subjects': [builder[ref] for ref in refs[:len(ids)] if ref in builder],
                'builder_subjects': builder}
    return {'activity': activity, 'detail': detail, 'metadata': metadata}


def install_request_caches(source):
    """Fresh per-request reuse: one group-preset read serves every effective-plan
    resolution, and each Builder module title is read once across plan and learning reads."""
    source._plan_preset_cache = {}
    source._builder_link_cache = {}
    source._training_activity_dates = None


@weekly_read_scope()
@request_read_scope()
def read_tab(source, kind, tab, request, *, canonical_contract=False, employer_performance=False, allow_partial_attendance=False):
    from .identity import learner_profile_for_source

    owner = canonical.require_profile(source.pk)
    source._canonical_profile = owner
    profile_options = {}
    if tab in ('monthly', 'training', 'overview'):
        from .training_plan_dashboard import TRAINING_PLAN_PROFILE_FIELDS
        profile_options['fields'] = TRAINING_PLAN_PROFILE_FIELDS
    profile = learner_profile_for_source(
        source, source.pk, heal=False,
        related=('programme_record', 'cohort_record', 'group_record'),
        **profile_options,
    )
    if profile is None or profile.pk != owner['id'] or profile.enrolment_id != source.pk:
        raise ServiceError('The consolidated learner identity needs review.', 'identity_review_required', 409)
    source._case_file_profile = profile
    # Enrolment display properties must reuse the canonical profile resolved
    # above.  Letting them resolve placement independently costs another
    # profile lookup plus one query for each normalized relationship.
    source.__dict__['_educational_placement'] = profile
    # Dashboard projections resolve authored content, schedule and progress in
    # their own learner-scoped readers.  All three need the normalized ownership
    # tree, not the component descriptions/settings pulled by the ORM managers.
    from .learning_plan import install_canonical_training_plan_modules
    install_canonical_training_plan_modules(source, profile)
    install_request_caches(source)
    if tab == 'training':
        from .dashboard_training import read_training
        return read_training(source, kind, owner, profile, request)
    if tab == 'monthly':
        from .dashboard_monthly import read_monthly
        return read_monthly(source, kind, owner, profile, request,
                            **({'canonical_contract': True} if canonical_contract else {}))
    if tab == 'overview':
        from .dashboard_overview import read_overview
        return read_overview(source, kind, owner, profile, request,
                             **({'employer_performance': True} if employer_performance else {}),
                             **({'allow_partial_attendance': True} if allow_partial_attendance else {}))
    raise LookupError('Dashboard not found.')


@require_GET
@learner_self_or_staff(kwarg='pk')
@learner_journal_view
@cached_learner_read('dashboard-tab', default_ttl=30)
def dashboard_tab(request, kind, pk, tab, canonical_contract=False):
    from .learner_detail import SOURCE_MODELS
    model = SOURCE_MODELS.get(kind)
    if model is None or tab not in ('monthly', 'training', 'overview'):
        return JsonResponse({'error': 'Dashboard not found.'}, status=404)
    measurement = None
    try:
        from .case_file_sources import source_for_case_file
        with measure_projection('dashboard-' + tab, kind=kind, learner_id=pk) as measurement:
            source = source_for_case_file(request, kind, pk)
            if source is None:
                from .training_plan_dashboard import TRAINING_PLAN_SOURCE_FIELDS
                source = model.all_learners.only(*dict.fromkeys([
                    *TRAINING_PLAN_SOURCE_FIELDS, 'username', 'employer_id',
                ])).get(pk=pk)
            with measurement.stage(tab):
                payload = read_tab(source, kind, tab, request,
                                   **({'canonical_contract': True} if canonical_contract else {}))
                if tab == 'overview':
                    from .dashboard_course_visibility import without_free_course_charts
                    payload = without_free_course_charts(payload, source)
    except model.DoesNotExist:
        return JsonResponse({'error': 'Learner not found.'}, status=404)
    except ServiceError as error:
        return JsonResponse({'error': str(error)}, status=error.status)
    except LookupError as error:
        return JsonResponse({'error': str(error)}, status=409)
    except DatabaseError as error:
        cause = error
        sqlstate = None
        while cause is not None and sqlstate is None:
            sqlstate = (
                getattr(cause, 'sqlstate', None)
                or getattr(cause, 'pgcode', None)
                or getattr(getattr(cause, 'diag', None), 'sqlstate', None)
            )
            cause = getattr(cause, '__cause__', None)
        log.warning(
            'Dashboard tab unavailable: %s database_error=%s sqlstate=%s alias=%s stage=%s statement=%s',
            tab,
            type(error).__name__,
            sqlstate or (measurement.failed_sqlstate if measurement else None),
            measurement.failed_query_alias if measurement else None,
            measurement.failed_stage if measurement else None,
            measurement.failed_statement if measurement else None,
            exc_info=True,
        )
        return JsonResponse({'error': 'Could not load your dashboard. Please retry.'}, status=503)
    response = JsonResponse(payload)
    response['Cache-Control'] = 'private, no-store'
    return response
