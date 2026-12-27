"""Read-only totals for the learner home card, scoped to its enrolment.

Activities and modules cover the My Learning programme. Assignment period
counts use the recorded start through Sunday of the current UK week.
"""
import logging
from math import isfinite

import psycopg
from django.db import DatabaseError, connections

from .active_users import completed_hours_value_from_progress
from .apprenticeship_agreement import _group_dates
from .attendance_lectures import lecture_register
from .subject_dates import as_date
from .training_plan_dashboard import rows
from .otjh_totals import completed_otjh
from . import canonical_learning, journal_sources
from .current_learning import actual_time_seconds
from .projection_performance import projection_stage

log = logging.getLogger(__name__)
ACCEPTED = {'accepted', 'partial'}
SUBMITTED = {'submitted_for_tutor_review', 'submitted', 'pending_review'}


def hours(value):
    try:
        value = float(value)
        return value if isfinite(value) and value >= 0 else None
    except (ValueError, TypeError):
        return None


def counts(items, predicate):
    return {'completed': sum(bool(predicate(item)) for item in items), 'total': len(items)}


def programme_start(source, owner):
    """Use the verified learner's programme date before the enrolment fallback.

    Imported enrolment dates can differ from the canonical learner record.
    Home already verifies this owner for hours and must use the same record
    for its reporting period. Cohort fallback remains available when absent.
    """
    start = as_date(owner.get('start_date'))
    return start if start is not None else _group_dates(source)[0]


def apply_canonical_home_metrics(home, metrics):
    """Overlay the learner/coach shared metrics without replacing home-only data."""
    if not metrics:
        return home
    result = {**home, 'otjh': {**home['otjh']}}
    otjh = metrics.get('otjh') or {}
    actual = otjh.get('completed_actual') if 'completed_actual' in otjh else otjh.get('actual')
    planned = otjh.get('planned')
    result['otjh'].update({
        'actual': actual,
        'planned': planned,
        'percent': round(actual / planned * 100, 2) if actual is not None and planned else None,
    })
    programme = metrics.get('programme') or {}
    result['activities'] = ({'completed': programme.get('completed'),
                             'total': programme.get('total')}
                            if programme.get('status') in {'ready', 'empty'} else None)
    return result


def _assigned_home_hours(home, source, owner, module_ids, register, records):
    """Reconcile assigned live credit against the same ledger used for Home."""
    from .live_session_progress import read_live_credits, supplement_module_hours

    actual = home['otjh']['actual']
    if actual is None or register is None or not module_ids:
        return home
    credits = read_live_credits(source, module_ids=module_ids, register=register)
    if not credits:
        return home
    if records is None:
        records = canonical_learning.entries_for(owner, training_summary=True)
    # A monthly snapshot has no per-occurrence lineage. Adding credits to it
    # would make it impossible to tell which sessions were already included.
    # Home already counts register hours even when the saved row has no module.
    # Use the projected lecture's module only to match supplementary credits.
    records = [
        {**row, 'module_ref': row['attendance_module_id']}
        if row.get('attendance_module_id') and not row.get('module_ref') else row
        for row in records
    ]
    extra = supplement_module_hours(
        {module: {'hours': {'actual': 0}} for module in module_ids}, records, credits)
    actual = round(actual + sum(item['hours']['actual'] for item in extra.values()), 4)
    planned = home['otjh']['planned']
    return {**home, 'otjh': {**home['otjh'], 'actual': actual,
                             'percent': round(actual / planned * 100, 2) if planned else None}}


def apply_monthly_home_hours(home, owner, *, records=None, canonical_metrics=None):
    """Use Monthly Logs' accepted total, including its cache-miss rules.

    Module completion credits are for component breakdowns. Adding them
    separately can diverge from Monthly Logs' accepted attendance ledger.
    Counts, submitted hours and the official programme plan stay independent.
    """
    from .monthly_actuals import monthly_snapshot

    saved = monthly_snapshot(owner)
    if saved is not None:
        actual = saved['training_plan_totals']['accepted_hours']
    elif canonical_metrics is not None or home['otjh']['actual'] is None:
        # read_home_progress already applied these reconciled programme totals.
        # Reuse them on a cache miss; no second ledger read or attendance top-up.
        return home
    else:
        from . import monthly_log_attendance
        from .attendance_otjh import additional_rows
        from django.utils import timezone

        records = (canonical_learning.entries_for(owner, monthly_summary=True)
                   if records is None else records)
        totals = canonical_learning.metrics_from_records(records, {})['otjh']
        attendance = additional_rows(records, monthly_log_attendance.read_rows(owner, now=timezone.now()))
        actual = totals['completed_actual'] + sum(item['actual_hours'] for item in attendance)
    actual = round(actual, 4)
    result = {**home, 'otjh': dict(home['otjh'])}
    planned = result['otjh']['planned']
    result['otjh'].update(actual=actual, percent=round(actual / planned * 100, 2) if planned else None)
    return result


def summarise_home(activities, native, progress, submissions, assigned, start, end,
                   lectures, historical_hours=0):
    """Aggregate explicit activity identities; never infer identity from titles."""
    activities = [dict(row) for row in activities]
    by_component = {str(row['id']): row for row in native}
    assignment_ids = {key for key, row in by_component.items() if row.get('type') == 'assignment'}
    assignment_ids.update(str(row['componentId']) for row in progress
                          if row.get('componentId') and row.get('componentType') == 'assignment')
    # Reflections can have a different activity id; component_ref is canonical.
    assignment_submissions = [row for row in submissions if row.get('activity_type', 'assignment') == 'assignment']
    marking = {}
    for row in assignment_submissions:
        component = str(row.get('component_ref') or row.get('activity_id') or '')
        if component in assignment_ids:
            marking[component] = row
    for row in activities:
        component_ids = row.get('component_ids') or ([str(row['id'])] if row.get('id') else [])
        decisions = [marking[key] for key in component_ids if key in marking]
        if decisions:
            # Submission is separate from completion until the tutor accepts it.
            row['completed'] = any(decision['status'] in ACCEPTED for decision in decisions)

    # An exported activity's hours belong to the activity, not each group it
    # appears in. Prefer the currently authored hours over the imported value.
    planned = {}
    for row in activities:
        key = ('legacy', str(row['activity_id'])) if row.get('activity_id') is not None else row['key']
        value = hours(row.get('expected_hours'))
        priority = int(row.get('expected_source') == 'native' or row['key'][0] == 'native')
        previous = planned.get(key)
        if previous is None or value is not None and (previous[0] is None or priority >= previous[1]):
            planned[key] = (value, priority)
    missing_hours = sum(value is None for value, _ in planned.values())
    total_hours = None if missing_hours else round(sum(value for value, _ in planned.values()), 4)

    # A saved assignment also creates a progress entry. Count its declared
    # hours once, in the bucket matching its latest tutor decision.
    # These records are already scoped to this learner. Retain earned time
    # when an activity is archived or replaced in the current curriculum, just
    # as the historical ledger retains previously completed learning.
    actual = completed_otjh(native, progress, assignment_submissions, historical_hours)
    submitted, missing_submitted = 0, 0
    for component, row in marking.items():
        if row.get('imported'):
            continue  # Already represented by the accepted historical ledger.
        value = hours(row.get('actual_time_hours'))
        if value is None:
            matching = [item for item in progress if str(item.get('componentId') or '') == component]
            # Use only recorded time here, never authored planned hours as actual.
            matching = [item for item in matching if item.get('reportedTime')
                        or item.get('claimedSeconds') is not None or item.get('verifiedSeconds') is not None]
            matching = [{key: value for key, value in item.items() if key not in {'expectedOtjh', 'expected_otjh'}}
                        for item in matching]
            value = completed_hours_value_from_progress(matching) if matching else None
        if row['status'] in SUBMITTED and component in assignment_ids:
            missing_submitted += value is None
            submitted += value or 0
    # Extra activities have their own identities and no assigned component.
    # Rows arrive oldest first, so a later review replaces the pending state.
    extras = {str(row['activity_id']): row for row in submissions
              if row.get('activity_type') == 'extra_activity' and row.get('activity_id')}
    for row in extras.values():
        if row.get('imported') or row.get('status') not in SUBMITTED:
            continue
        seconds = actual_time_seconds(row.get('actual_time_hours'))
        missing_submitted += seconds is None
        submitted += seconds / 3600 if seconds is not None else 0
    submitted = None if missing_submitted else round(submitted, 4)

    undated = sum(not as_date(row.get('date')) or bool(row.get('date_needs_review')) for row in activities)
    period = [row for row in activities if start and not row.get('date_needs_review')
              and (day := as_date(row.get('date'))) and start <= day <= end]
    assignments = [row for row in period if str(row.get('type') or '').lower() == 'assignment']
    attendance = None if lectures is None or not start else counts(
        [row for row in lectures if (day := as_date(row.get('session_date'))) and start <= day <= end],
        lambda row: row.get('attendance_status') in {'present', 'late'},
    )

    # Unite historical and current module identities only through explicit
    # component export links. Include assigned modules that have no activities.
    parents = {}

    def root(key):
        parents.setdefault(key, key)
        while parents[key] != key:
            key = parents[key]
        return key

    for row in activities:
        subject = root(row['subject'])
        if row.get('module_id'):
            parents[root(f"current:{row['module_id']}")] = subject
    module_rows = {}
    for module_id, _ in assigned:
        module_rows.setdefault(root(f'current:{module_id}'), [])
    for row in activities:
        module_rows.setdefault(root(row['subject']), []).append(row)
    modules = counts(list(module_rows.values()), lambda items: bool(items) and all(row['completed'] for row in items))
    return {
        'period': {'start': start.isoformat() if start else None, 'end': end.isoformat(), 'timezone': 'Europe/London'},
        'otjh': {'actual': actual, 'submitted': submitted, 'planned': total_hours,
                 'percent': round(actual / total_hours * 100, 2) if actual is not None and total_hours else None,
                 'missingPlannedActivities': missing_hours},
        'activities': counts(period, lambda row: row['completed']) if start else None,
        'assignments': counts(assignments, lambda row: row['completed']) if start else None,
        'lectures': attendance, 'modules': modules, 'undatedActivities': undated,
    }


def read_home_progress(
    source, kind, activities, native, progress, assigned, end, *,
    attendance_module_ids=None, canonical_metrics=None, reuse_attendance_register=False, canonical_records=None,
    attendance_required=False, visible_catalogue=False,
):
    owner = getattr(source, '_canonical_profile', None) or canonical_learning.require_profile(source.pk)
    with projection_stage('programme_dates'):
        start = programme_start(source, owner)
    with projection_stage('submissions'), connections['enrolment'].cursor() as cur:
        cur.execute('''SELECT activity_type, activity_id, component_ref, status, actual_time_hours,
            full_submission->>'submissionOrigin' = 'imported_legacy' AS imported
            FROM "Learner".learning_reflection_submissions
            WHERE learner_kind=%s AND learner_id=%s AND activity_type='assignment'
            ORDER BY submitted_at NULLS FIRST,id''', [kind, owner['id']])
        submissions = rows(cur)
        cur.execute('''SELECT 'extra_activity' AS activity_type,'extra:' || id::text AS activity_id,
            NULL::text AS component_ref,
            CASE status WHEN 'pending' THEN 'submitted_for_tutor_review'
                WHEN 'approved' THEN 'accepted' WHEN 'returned' THEN 'rejected' ELSE status END AS status,
            (requested_minutes::numeric/60)::text AS actual_time_hours,FALSE AS imported
            FROM "Learner".extra_activities WHERE learner_kind=%s AND learner_id=%s
            ORDER BY submitted_at NULLS FIRST,id''', [kind, owner['id']])
        submissions.extend(rows(cur))
        historical_hours = 0
    try:
        # A verified SSOT owner is the enrolment's single learner profile.
        with projection_stage('attendance_register'):
            read_register = lecture_register
            if attendance_required:
                from .required_attendance import read_required_attendance
                read_register = lambda *args, **kwargs: read_required_attendance(lecture_register, *args, **kwargs)
            # Without a programme start, summarise_home returns lectures=None.
            # KBC cannot affect that result or canonical LMS/Teams credits.
            credit_only = canonical_records is not None or (attendance_required and not start)
            lectures = read_register(source, module_ids=attendance_module_ids,
                                        **({'learner_profile_id': owner['id']} if owner else {}),
                                        **({'credit_projection': True} if credit_only else {}))
    except (DatabaseError, psycopg.Error):
        log.warning('Home attendance unavailable for enrolment %s', source.pk, exc_info=True)
        lectures = None
    with projection_stage('card_aggregation'):
        home = summarise_home(
            activities, native, progress, submissions, assigned, start, end, lectures, historical_hours,
        )
    # Actual and Planned are one programme-wide SSOT pair. Missing consolidated
    # identity fails closed instead of switching to another data source.
    with projection_stage('canonical_hours'):
        metrics = canonical_metrics if canonical_metrics is not None else canonical_learning.metrics(source.pk)
    result = apply_canonical_home_metrics(home, metrics)
    if visible_catalogue:
        count_catalogue = metrics and (metrics.get('programme') or {}).get('status') in {'ready', 'empty'}
        if count_catalogue:
            from .models import LearnerProfile
            from .learning_progress import read_learning_progress
            owner = owner or canonical_learning.require_profile(source.pk)
            profile = LearnerProfile(id=owner['id'], enrolment_id=source.pk)
            learning = read_learning_progress(source, profile, owner=owner, include_free_courses=True)
            result['activities'] = learning['activities']
            result['modules'] = learning['moduleTotals']
            result['freeCourses'] = learning.get('freeCourses')
    else:
        modules = []
        # The activity denominator is the complete assigned catalogue, exactly as
        # in My Learning, not the number of saved progress entries. Reuse its final
        # calculation (including retained quizzes and live attendance).
        count_catalogue = metrics and (metrics.get('programme') or {}).get('status') in {'ready', 'empty'}
        if count_catalogue:
            from .models import LearnerProfile
            from .module_progress import canonical_module_progress, progress_projection_from_rows
            from .student_activity_access import student_activity_available
            from .student_activity_data import summarize_activities
            owner = owner or canonical_learning.require_profile(source.pk)
            profile = LearnerProfile(id=owner['id'], enrolment_id=source.pk)
            # The shared module counter needs catalogue identities/completion, not
            # another programme hours/KSB/ledger response. Reuse this request's
            # records only when they already have the Student journal perspective;
            # a Coach view still keeps its independent hours perspective.
            student_records = canonical_records if journal_sources.enabled() else None

            def read_projection():
                activity = canonical_learning.source_subjects(
                    source.pk, summarize_activities, owner=owner, records=student_records,
                    include_totals=False, include_ledger=False,
                ) if student_activity_available(source.aptem_id) else None
                detail, current, entries, titles = progress_projection_from_rows(
                    native, progress, assigned)
                return activity, detail, current, entries, titles

            modules = canonical_module_progress(source, profile, read_projection=read_projection,
                                                register=lectures,
                                                register_module_ids=attendance_module_ids)
        from .home_free_courses import training_modules
        # Some assigned modules have no visible cards. Resolve their Free Course
        # identities in the same query without including them in the card counts.
        assigned_ids = {f'current:{key}': key for key, _ in assigned} if metrics else {}
        missing = assigned_ids.keys() - {m['id'] for m in modules}
        training = training_modules([*modules, *({'id': key} for key in missing)], owner['id'])
        training_ids = {m['id'] for m in training}
        if count_catalogue:
            modules = [m for m in modules if m['id'] in training_ids]
            result['activities'] = {'completed': sum(module['completed'] for module in modules),
                                    'total': sum(module['total'] for module in modules)}
            result['modules'] = counts(modules, lambda module: module['total'] > 0
                                       and module['completed'] == module['total'])
    with projection_stage('monthly_actuals'):
        # Assigned cards affect completion counts, not the accepted programme
        # total. Keep the same hour authority as Monthly Logs for every plan.
        result = apply_monthly_home_hours(result, owner, records=canonical_records, canonical_metrics=metrics)
    planned = (metrics.get('otjh') or {}).get('planned') if metrics else None
    result['otjh']['missingPlannedActivities'] = 0 if planned is not None else None
    from .home_free_courses import actual_hours
    result['otjh']['freeCourseActual'] = actual_hours(owner, canonical_records)
    return result
