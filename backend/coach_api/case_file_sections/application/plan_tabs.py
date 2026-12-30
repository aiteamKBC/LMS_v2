"""The learning-plan, assignments, monthly-focus and OTJH/KSB tabs: each source read once,
with only the projection the tab uses.
"""

import re
from datetime import datetime


def build_tab(context, section, month=None):
    """Read each source once and send only projections consumed by this tab."""
    if section == 'otjh-ksb':
        from coach_api.otjh_ksb import read_otjh_ksb
        return read_otjh_ksb(context)
    if section == 'monthly-focus':
        from coach_api.monthly_focus import read_monthly_focus
        return read_monthly_focus(context, month)
    if section == 'assignments':
        parts = context.parallel({**{resource: lambda resource=resource: context.payload(resource)
                                    for resource in ('covers', 'contract', 'statuses')},
                                  'detail': lambda: read_assignment_detail(context)})
        # Marking is already included in learner-detail's componentMarkingStatus.
        # Loading the queue a second time would duplicate the same source rows.
        return normalize_assignments(parts)
    readers = {resource: lambda resource=resource: context.payload(resource)
               for resource in ('schedule', 'week', 'hours')}
    if section == 'learning-plan':
        readers['detail'] = lambda: read_plan_detail(context)
    if section == 'learning-plan':
        readers['covers'] = lambda: context.payload('covers')
        if context.profile.aptem_id:
            readers['activity'] = lambda: context.payload('activity')
    parts = context.parallel(readers)
    schedule = parts['schedule']
    if section != 'learning-plan':
        schedule['modules'] = [{key: value for key, value in module.items()
                            if key not in {'description', 'learning_outcomes'}}
                           for module in schedule.get('modules', [])]
    week = parts['week']
    hours = parts['hours']
    hours = {'learner': {'planned_end_date': hours.get('learner', {}).get('planned_end_date')},
             'training_plan_totals': hours.get('training_plan_totals'),
             'months': [{key: value for key, value in row.items() if key in {
                 'month', 'actual_hours', 'not_accepted_hours', 'training_plan_target'}}
                 for row in hours.get('months', [])]}
    result = {'schedule': schedule, 'week': week, 'hours': hours}
    if section == 'learning-plan':
        result['detail'] = parts['detail']
    if section == 'learning-plan':
        result['covers'] = parts['covers']
        if 'activity' in parts:
            result['activity'] = parts['activity']
    return result


def read_assignment_detail(context, *, include_progress=True):
    """Reuse authored plan/marking rules without running detail's repair writes."""
    from learner_api.learner_detail import _resolve_from_master
    from learner_api.learning_plan import (
        effective_training_plan,
        install_canonical_training_plan_module_ids,
    )
    from learner_api.mappers import (
        _component_marking_statuses,
        flatten_training_plan,
        get_training_plan,
    )
    install_canonical_training_plan_module_ids(context.source, context.profile)
    modules, weeks, components = flatten_training_plan(get_training_plan(context.source))
    modules, weeks, components = _resolve_from_master(modules, weeks, components,
                                           assigned_modules=effective_training_plan(context.source), compact=True)
    progress = [{'kind': row.kind, 'componentId': row.component_ref, 'passed': row.passed}
                for row in context.profile.progress_entries.only('kind', 'component_ref', 'passed', 'submitted_at')
                if row.kind in {'video', 'component'} or row.kind == 'quiz_reading' and row.submitted_at] if include_progress else []
    return {'modules': modules, 'week': weeks, 'components': components,
            'componentMarkingStatus': _component_marking_statuses(context.source, context.profile),
            'componentProgress': progress}


def read_plan_detail(context):
    """Read-only journey fields; preserve the existing progress projection."""
    detail = read_assignment_detail(context, include_progress=False)
    from learner_api.models import _serialise_quiz_ref
    fields = {'kind': 'kind', 'moduleId': 'module_ref', 'moduleTitle': 'module_title',
              'weekId': 'week_ref', 'weekTitle': 'week_title', 'componentId': 'component_ref',
              'componentTitle': 'component_title', 'componentType': 'component_type',
              'attempt': 'attempt', 'passed': 'passed', 'feedback': 'feedback', 'timeTaken': 'time_taken'}
    entries = context.profile.progress_entries.only(
        'id', 'learner_id', *fields.values(), 'quiz_ref', 'grade', 'achieved_score',
        'total_score', 'expected_otjh', 'started_at', 'submitted_at').prefetch_related('ksb_links')
    progress = []
    for entry in entries:
        if entry.kind == 'activity_event':
            continue
        row = {key: getattr(entry, field) for key, field in fields.items()}
        row['quizId'] = _serialise_quiz_ref(entry.quiz_ref)
        for key, field in {'grade': 'grade', 'achievedScore': 'achieved_score',
                           'totalScore': 'total_score', 'expectedOtjh': 'expected_otjh'}.items():
            value = getattr(entry, field)
            row[key] = float(value) if value is not None else None
        for key, field in {'startedAt': 'started_at', 'submittedAt': 'submitted_at'}.items():
            value = getattr(entry, field)
            row[key] = value.isoformat() if value else ''
        row['ksbs'] = [link.ksb_code for link in entry.ksb_links.all()]
        progress.append(row)
    detail.update({
        'id': str(context.profile.enrolment_id),
        'learnerStartDate': str(context.source.learner_start_date or ''),
        'learnerEndDate': str(context.source.learner_end_date or ''),
        'quizAttempts': [row for row in progress if row.get('kind', 'quiz') == 'quiz'],
        'videoProgress': [row for row in progress if row.get('kind') == 'video'],
        'componentProgress': [row for row in progress if row.get('kind') == 'component'
                              or row.get('kind') == 'quiz_reading' and row.get('submittedAt')],
    })
    return detail


def normalize_assignments(parts):
    from learner_api.progress_rules import progress_counts_as_achieved
    detail, metadata, contract = parts['detail'], parts['covers'], parts['contract']
    if not isinstance(parts['statuses'].get('statuses'), list):
        raise ValueError('Assignment statuses are unavailable.')
    statuses = {row['activityId']: row for row in parts['statuses']['statuses']
                if row.get('activityType') == 'assignment'}
    completed = {row['componentId'] for field in ('videoProgress', 'componentProgress')
                 for row in detail.get(field, []) if row.get('componentId')
                 and progress_counts_as_achieved(row.get('kind'), row.get('passed'))}
    groups, seen = {}, set()
    for component in detail.get('components', []):
        identity = component.get('componentId')
        if not identity or identity in seen or str(component.get('type') or '').strip().lower().replace('-', '_') != 'assignment':
            continue
        seen.add(identity)
        marking = detail.get('componentMarkingStatus', {}).get(identity)
        submitted = statuses.get(identity, {})
        status = submitted.get('status') or (marking or {}).get('status') or ('completed' if identity in completed else 'todo')
        count = submitted.get('submissionCount')
        if status in {'', 'todo', 'draft'} and not (isinstance(count, int) and count > 0):
            continue
        schedule = metadata.get('activity_dates', {}).get(identity)
        if schedule and schedule.get('date_source') not in {'original_created_at', 'source_date', 'undated'}:
            day = '' if schedule.get('date_needs_review') else (schedule.get('date') or '')[:10]
        else:
            day = (component.get('sessionDate') or '')[:10]
        try:
            day = datetime.strptime(day, '%Y-%m-%d').date().isoformat() if re.fullmatch(r'\d{4}-\d{2}-\d{2}', day) else ''
        except ValueError:
            day = ''
        month = day[:7]
        row = {key: component.get(key) for key in ('component', 'module', 'week')}
        row.update(id=identity, status=status, date=day, marking=marking)
        if isinstance(count, int) and count >= 0:
            row['submissionCount'] = count
        groups.setdefault(month, []).append(row)
    return {'months': [{'month': month, 'label': contract.get('months', {}).get(month, {}).get('label', '').strip(),
                        'assignments': sorted(rows, key=lambda row: row['date'])}
                       for month, rows in sorted(groups.items(), key=lambda item: (bool(item[0]), item[0]), reverse=True)],
            'errors': []}
