"""Request-scoped Coach reads from the current domain tables.

No durable dashboard snapshot, repair writes, worker scheduling or Graph calls.
Learner identity remains the canonical profile ID throughout the aggregation.
"""
from datetime import timedelta

from django.db.models.functions import Lower, Trim
from django.utils import timezone

from .context import CoachDashboardContext
from .completed_reviews import apply_completed_review_dates, saved_completed_review_dates
from .otjh import refresh_otjh_rows


def load_profiles(owner_emails, *, plans=True):
    from coach_api import views as domain

    emails = sorted({domain.normalize_email(email) for email in owner_emails if email})
    if not emails:
        return []
    query = (domain.LearnerProfile.objects.annotate(owner_key=Lower(Trim('coach_email')))
        .filter(owner_key__in=emails).exclude(full_name__isnull=True).exclude(full_name='')
        .select_related('programme_record', 'cohort_record', 'group_record')
        .order_by('full_name', 'id'))
    if plans:
        from django.db.models import Prefetch
        from learner_api.models import LearnerTrainingPlanModule, LearnerTrainingPlanWeek, LearnerTrainingPlanComponent
        components = LearnerTrainingPlanComponent.objects.only(
            'id', 'plan_week_id', 'position', 'retired_at', 'curriculum_component_id', 'curriculum_component__title',
            'curriculum_component__status')
        weeks = LearnerTrainingPlanWeek.objects.only(
            'id', 'plan_module_id', 'position', 'curriculum_week_id', 'curriculum_week__title',
            'curriculum_week__status').prefetch_related(
                Prefetch('components', queryset=components))
        modules = LearnerTrainingPlanModule.objects.only(
            'id', 'learner_id', 'position', 'curriculum_module_id', 'curriculum_module__title').prefetch_related(
                Prefetch('weeks', queryset=weeks))
        query = query.prefetch_related('ksb_standard__definitions', Prefetch('plan_modules', queryset=modules))
    rows = list(query)
    source_rows = domain.fetch_source_schedule_rows(rows, fields=(
        'id', 'username', 'email', 'learner_type', 'aptem_id', 'start_date', 'end_date', 'planned_hours',
        'learner_start_date', 'learner_end_date', 'apprenticeship_end_date',
        'practical_period_end_date', 'employer_id', 'line_manager', 'employer',
        'organization', 'contacts',
        # Current week/target pace from the prefetched canonical plan and the
        # profile start date (plan_pacing_source); the retired enrolment
        # Training_plan JSON (~80 KB a learner) is not loaded.
    ))
    for row in rows:
        row._caseload_source = domain.resolve_caseload_source_row(
            row, commercial_rows=source_rows[0], enrolment_rows=source_rows[1])
    if plans:
        # Removed videos leave pacing as they leave learner detail: one read.
        from learner_api.learning_plan import install_plan_removed_videos
        install_plan_removed_videos(rows)
    return rows


def learner_metrics(rows, *, today, detail=False, compact=False):
    from coach_api import views as domain

    learners = ([{'id': str(row.id), 'enrollmentStatus': domain.normalize_program_status(row.programme_status)} for row in rows]
                if compact else [domain.serialize_caseload_dashboard_learner(row, include_plan=detail) for row in rows])
    refresh_otjh_rows({'learners': learners}, rows, today=today)
    attendance = current_attendance(rows)
    if detail:
        canonical = domain.caseload_canonical_metrics(rows, learner_workspace=True)
        progress = domain.caseload_dashboard_progress_projections(rows, ksb_rows=[
            row for row in rows if ((canonical.get(int(row.id)) or {}).get('ksb') or {}).get('status') != 'ready'])
    for row, learner in zip(rows, learners):
        domain.apply_attendance_summary(learner, attendance.get(str(row.id)))
        learner['attendanceAvailable'] = bool(learner.get('attendanceRateAvailable'))
        if detail:
            learner.update(progress.get(int(row.id), {}))
            # Programme/KSB facts belong to the learner projection. OTJH stays
            # on the Profile calculation above, with its own accepted-hours rule.
            otjh = {key: value for key, value in learner.items() if key.startswith('otjh')}
            domain.apply_canonical_learner_metrics(learner, canonical.get(int(row.id)), learner_workspace=True)
            learner.update(otjh)
    return learners


def current_attendance(profiles, *, cached=False, inputs=None):
    """Batch the current Learner Overview's saved-register reader and rule."""
    from collections import defaultdict
    from django.db import connections
    from coach_api.bulk_register import register_rows
    from learner_api.attendance import fetch_kbc_attendance_rows_bulk
    from learner_api.attendance_rules import attendance_outcome
    from learner_api.dashboard_overview import attendance_to_date
    from learner_api.attendance import _summarize_attendance
    from curriculum_api.attendance.domain.live_history import merge_live_over_kbc
    from learner_api.student_activity_access import student_activity_available

    profiles = [row for row in profiles if row._caseload_source is not None]
    if not profiles:
        return {}
    if cached:
        from .chart_cache import attendance_summaries
        return attendance_summaries(profiles)
    by_source = {row.enrolment_id: row for row in profiles}
    identities = [{'aptem_id': row._caseload_source.aptem_id, 'learner_id': row.enrolment_id,
                   'learner_name': row.full_name, 'learner_email': row.email}
                  for row in profiles if student_activity_available(row._caseload_source.aptem_id)]
    historical = defaultdict(list)
    if inputs is not None:
        historical_rows, live, modules = inputs
    else:
        historical_rows = fetch_kbc_attendance_rows_bulk(identities) if identities else []
        live = register_rows(profiles)
        modules = defaultdict(set)
        with connections['enrolment'].cursor() as cursor:
            cursor.execute('SELECT learner_id,curriculum_module_id FROM "Learner".learner_training_plan_modules WHERE learner_id=ANY(%s)',
                           [[row.id for row in profiles]])
            for profile_id, module_id in cursor.fetchall():
                modules[profile_id].add(str(module_id))
    for item in historical_rows:
        if item.get('learner_id') in by_source:
            historical[str(by_source[item['learner_id']].id)].append(item)
    now = timezone.now()
    def counted(items, prefix, profile):
        return [{**item, 'learner_email': profile.email, 'learner_name': profile.full_name,
                 'sessionDate': item['session_date'].isoformat(),
                 'recordKey': f"{prefix}:{item['session_id']}"}
                for item in items if attendance_outcome(item, now)[1]]
    result = {}
    for profile in profiles:
        key = str(profile.id)
        current = [item for item in live.get(key, []) if not item.get('module_catalogue_id')
                   or str(item['module_catalogue_id']) in modules[profile.id]]
        saved = counted(historical[key], 'kbc', profile), counted(current, 'live', profile)
        summary = attendance_to_date(profile._caseload_source, profile, now=now, register=saved)
        if summary:
            summary = {**_summarize_attendance(merge_live_over_kbc(*saved), now=now), **summary}
            day = summary.get('lastSessionDate')
            result[key] = {'attendance': summary.get('attendanceRate'), 'hasAttendance': True,
                'sessions': summary['sessions'], 'present': summary['present'], 'absent': summary['absent'],
                'consecutiveMissed': summary.get('consecutiveMissed', 0),
                'lastSessionDate': day.isoformat() if hasattr(day, 'isoformat') else day,
                'lastSession': summary.get('lastSession')}
    return result


def performance_learner_metrics(owner_emails, *, today, metric='all'):
    """One scoped batch for the directory; no query or dashboard per coach."""
    from coach_api.caseload.domain.status import normalize_program_status

    rows = load_profiles(owner_emails, plans=False)
    rows = [row for row in rows if normalize_program_status(row.programme_status) == 'active']
    if metric == 'all':
        metrics = learner_metrics(rows, today=today, compact=True)
    else:
        metrics = [{'id': str(row.id), 'enrollmentStatus': 'active'} for row in rows]
        if metric == 'otjh':
            from .chart_cache import otjh_totals
            refresh_otjh_rows({'learners': metrics}, rows, today=today, totals=otjh_totals(rows))
        elif metric == 'attendance':
            from coach_api.caseload.domain.learner_rows import apply_attendance_summary
            attendance = current_attendance(rows, cached=True)
            for row, learner in zip(rows, metrics):
                apply_attendance_summary(learner, attendance.get(str(row.id)))
        else:
            raise ValueError('Unknown performance metric')
    result = {email: {'rates': [], 'onTrack': 0, 'needAttention': 0, 'atRisk': 0, 'unavailable': 0,
                      'otjhAvailable': True} for email in owner_emails}
    for row, learner in zip(rows, metrics):
        if learner.get('enrollmentStatus') != 'active':
            continue
        item = result[row.owner_key]
        if learner.get('attendanceRateAvailable') and learner.get('attendanceRate') is not None:
            item['rates'].append(learner['attendanceRate'])
        key = {'on-track': 'onTrack', 'need-attention': 'needAttention', 'at-risk': 'atRisk'}.get(learner.get('otjhRagStatus'))
        if key:
            item[key] += 1
        else:
            item['otjhAvailable'] = False
            item['unavailable'] += 1
    for item in result.values():
        rates = item.pop('rates')
        item['attendanceRate'] = round(sum(rates) / len(rates)) if rates else None
    return result


def load_meetings(owner_email, owner_name, rows, *, start, end):
    from .calendar import calendars
    return calendars({owner_email: owner_name}, rows, start=start, end=end)[owner_email]


def build_current(owner_email, *, section=None, today=None):
    from coach_api import views as domain
    from coach_api.selectors.dashboard.marking import dashboard_marking_projection

    today = today or timezone.localdate()
    rows = load_profiles([owner_email], plans=section in (None, 'learners'))
    owner_name = domain.coach_staff_display_name(owner_email) or next(
        (row.coach_name for row in rows if row.coach_name), 'Coach')
    visible = [row for row in rows if not domain.is_hidden_caseload_programme_status(domain.get_lms_row_program_status(row))]
    payload = {'owner': {'name': owner_name, 'email': owner_email}, 'errors': {},
               'readModel': {'version': 24, 'source': 'current-tables', 'refreshedAt': timezone.now().isoformat()}}
    if section != 'meetings':
        payload['learners'] = learner_metrics(visible, today=today, detail=section in (None, 'learners'))
        if section in (None, 'learners', 'risk'):
            dates = saved_completed_review_dates(visible, owner_email=owner_email, owner_name=owner_name)
            for learner in payload['learners']:
                apply_completed_review_dates(learner, dates.get(int(learner['id']), {}))
    if section in (None, 'summary', 'meetings', 'learners'):
        payload['meetings'] = load_meetings(owner_email, owner_name, rows,
            start=today - timedelta(days=31), end=today + timedelta(days=90))
    if section in (None, 'summary'):
        context = CoachDashboardContext(owner_email, today)
        context.rows = rows
        payload['marking'] = dashboard_marking_projection(context)
    if section is None:
        payload['assignedGroups'] = domain.fetch_official_assigned_groups(owner_email, owner_name)
        plans = {int(row.id): row.training_plan for row in rows}
        components = [component for plan in plans.values()
                      for week in domain.curriculum_monthly_target_hours_weeks(plan) for component in week]
        payload['monthlyRisk'] = domain.build_monthly_risk_history(rows,
            domain.caseload_progress_history(rows), domain.curriculum_expected_otjh_by_component_id(components),
            today=today, hydrated_plans_by_learner=plans)
    return payload
