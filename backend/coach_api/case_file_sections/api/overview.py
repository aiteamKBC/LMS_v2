"""The Overview tab: whole-programme totals for progress, attendance, OTJH and KSBs, and
the module picker.
"""

from math import floor

from coach_api.case_file_sections.api.case_file_context import CaseFileContext
from learner_api import canonical_learning


def merge_overview_subjects(subjects, schedule):
    """Match dashboardPlanSubjects' verified-link merging and availability rules."""
    groups = {}
    links = schedule.get('moduleLinks', {})
    for subject in subjects:
        module_id = subject['id'][8:] if subject['id'].startswith('current:') else None
        matches = [item for item in subjects if item.get('source') == 'legacy'
                   and links.get(item['id'], {}).get('id') == module_id] if module_id else []
        key = matches[0]['id'] if len(matches) == 1 else subject['id']
        previous = groups.get(key)
        row = {**subject, 'id': key, 'title': links.get(key, {}).get('title') or subject['title']}
        row['total'] = (previous or {}).get('total', 0) + subject.get('total', 0)
        row['completed'] = (previous or {}).get('completed', 0) + subject.get('completed', 0)
        row['dates'] = sorted(set((previous or {}).get('dates', []) + subject.get('dates', [])))
        if previous:
            old, new = previous.get('ksbProgress'), subject.get('ksbProgress')
            row['ksbProgress'] = {name: old[name] + new[name] for name in ('completed', 'total')} if old and new else None
            old, new = previous.get('directHours'), subject.get('directHours')
            row['directHours'] = old + new if old is not None and new is not None else None
        groups[key] = row
    return sorted(groups.values(), key=lambda row: (row['title'].casefold(), row['id']))


def overview_percent(done, total):
    """Match the Overview chart's two-decimal, capped percentage boundary."""
    if done is None or total is None:
        return None
    return min(100, floor(done / total * 10000 + 0.5) / 100) if total > 0 else 0


def read_overview_learning(context):
    """One canonical record read serves totals and recorded course counts."""
    owner = (context.canonical_owner() if callable(getattr(context, 'canonical_owner', None))
             else canonical_learning.require_profile(context.profile.enrolment_id))
    records = canonical_learning.entries_for(owner, overview_only=True)
    # Keep source_subjects' completion semantics separate from the workspace
    # enrichment used by metrics_bulk. Neither changes stored accepted hours.
    workspace = [{**record, 'completed': canonical_learning.counts_as_completed(record)}
                 for record in records]
    metrics = canonical_learning.metrics_from_records(workspace, {}, include_ksb_points=False)
    metrics['otjh']['planned'] = canonical_learning.programme_planned_hours(
        context.profile.enrolment_id, owner=owner)
    return metrics, None


def build_overview(context):
    """Programme totals and a small module picker; measures load on selection."""
    from learner_api.module_progress import canonical_module_progress, compact_module_progress
    from coach_api.overview_modules import read_overview_catalogue, project_overview_index

    def progress():
        if not isinstance(context, CaseFileContext):
            return canonical_module_progress(context.source, context.profile)
        from coach_api.learning_plan_projection import canonical_progress_facts, read_journey
        read_journey(context)
        register = context.attendance_register()
        # learner_rows is scoped by the saved normalized register. Its rows can
        # legitimately be empty for an assigned module with no occurrences, so
        # the assignment projection (not returned rows) is the coverage proof.
        module_ids = set(context._learning_plan_facts[2]['_assigned_ids'])
        return canonical_module_progress(
            context.source,
            context.profile,
            owner=context.canonical_owner(),
            read_projection=lambda: canonical_progress_facts(context),
            register=register,
            register_module_ids=module_ids,
        )

    parts = context.parallel({
        'progress': progress,
        'learning': lambda: read_overview_learning(context),
        # Read the established attendance projection without catch-up writes.
        'attendance': lambda: (
            (context.attendance_contract() or {}).get('summary', {})
            if isinstance(context, CaseFileContext)
            else context.payload('summary').get('attendance') or {}
        ),
        'catalogue': lambda: read_overview_catalogue(context),
    })
    metrics, _ = parts['learning']
    attendance = parts['attendance']
    rows = compact_module_progress(parts['progress'])
    # Reuse the established source/profile precedence and business-date pacing.
    from coach_api.selectors.otjh import learner_programme_window
    from coach_api.caseload.application.metrics import apply_otjh_to_date_metrics
    start, end = learner_programme_window(context.profile, context.source)
    hours = metrics['otjh']
    paced = apply_otjh_to_date_metrics({'otjhCompleted': hours['actual'],
        'otjhPlanned': hours['planned'], 'otjhProgrammeStartDate': start, 'plannedEndDate': end})
    target = paced['otjhTargetAsOfToday']
    return {'wholeProgrammeProgress': {
        'overall': {key: metrics['programme'][key] for key in ('completed', 'total', 'percent')},
        'attendance': {**{key: attendance.get(key) for key in ('present', 'sessions')},
                       'percent': overview_percent(attendance.get('present'), attendance.get('sessions'))},
        'otjh': {'actual': hours['actual'], 'targetToDate': target, 'planned': hours['planned'],
                 'percent': overview_percent(hours['actual'], target)},
        'ksb': {key: metrics['ksb'][key] for key in ('completed', 'total', 'percent')},
    }, 'programmeProgress': rows, 'moduleIndex': project_overview_index(parts['progress'], parts['catalogue'])}
