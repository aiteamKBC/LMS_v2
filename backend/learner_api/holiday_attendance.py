"""Read the curriculum holiday plan before counting a recurring lecture."""
from collections import defaultdict
from datetime import datetime, timezone
import json
import logging
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.db import DatabaseError, connections

from curriculum_api.calendar_policy import apply_holiday_choices, read_policy
from curriculum_api.live_holiday_policy import closed_week_ids
from curriculum_api.session_component_identity import TIMEZONE_ALIASES
from .weekly_read_cache import reuse_weekly_read


logger = logging.getLogger(__name__)

# Only read planning data for scheduled, evidence-free occurrences near an
# official holiday. The exact week and applicable holidays are resolved below
# for the assigned module, which can differ from the owner of the Teams series.
HOLIDAY_CONTEXT_SQL = """
WITH holidays AS MATERIALIZED (
    SELECT id, title, holiday_date, division
    FROM curriculum.england_holidays WHERE division = 'england-and-wales'
), requested AS (
    SELECT * FROM unnest(%s::text[], %s::text[]) AS r(module_id, occurrence_id)
), nearby AS (
    SELECT r.module_id, o.id, o.live_session_id, o.session_number, o.scheduled_start, s.timezone
    FROM requested r
    JOIN curriculum.live_session_occurrences o ON o.id = r.occurrence_id
    JOIN curriculum.live_sessions s ON s.id = o.live_session_id
    WHERE o.status = 'scheduled' AND s.status = 'active'
      AND lower(trim(s.provider)) = 'microsoft teams' AND s.meeting_type IN ('live-session', 'linked-external')
      AND s.repeat_pattern IN ('weekly', 'weekdays', 'daily')
      AND o.actual_start IS NULL AND o.actual_end IS NULL
      AND coalesce(o.participant_count, 0) = 0 AND coalesce(o.attendance_report_id, '') = ''
      AND EXISTS (SELECT 1 FROM holidays h WHERE h.holiday_date
                  BETWEEN o.scheduled_start::date - 7 AND o.scheduled_start::date + 7)
      AND NOT EXISTS (SELECT 1 FROM curriculum.live_session_attendance a WHERE a.occurrence_id = o.id)
      AND NOT EXISTS (SELECT 1 FROM curriculum.live_session_learner_attendance a WHERE a.occurrence_id = o.id)
      AND NOT EXISTS (SELECT 1 FROM curriculum.live_session_artifacts a WHERE a.occurrence_id = o.id)
), by_module AS (
    SELECT n.module_id, jsonb_agg(to_jsonb(n) - 'module_id') AS occurrences
    FROM nearby n GROUP BY n.module_id
)
SELECT b.occurrences,
       jsonb_build_object(
           'module_catalogue_id', m.module_catalogue_id, 'cohort_id', m.cohort_id,
           'start_date', m.start_date, 'end_date', m.end_date,
           'weeks_number', m.weeks_number, 'sessions_number', m.sessions_number,
           'schedule_mode', m.schedule_mode, 'session_week_day', m.session_week_day,
           'session_start_time', m.session_start_time, 'session_end_time', m.session_end_time,
           'weekly_schedule', m.weekly_schedule, 'week_starts_on', m.week_starts_on,
           'week_boundary_mode', m.week_boundary_mode, 'calendar_policy', m.calendar_policy,
           'session_overrides', to_jsonb(m)->'session_overrides'
       ) AS module,
       jsonb_build_object('schedule', to_jsonb(g)->>'schedule', 'session_week_day', g.session_week_day,
           'session_start_time', g.session_start_time, 'session_end_time', g.session_end_time) AS delivery_group,
       CASE WHEN co.cohort_id IS NOT NULL THEN jsonb_build_object(
           'start_date', co.start_date, 'calendar_policy', co.calendar_policy,
           'excluded_holiday_ids', co.excluded_holiday_ids) END AS cohort,
       (SELECT jsonb_agg(jsonb_build_object(
           'id', w.id, 'week_number', w.week_number, 'components', coalesce(live.components, '[]'::jsonb)
        ) ORDER BY w.display_order, w.week_number, w.id)
        FROM curriculum.weeks w
        LEFT JOIN LATERAL (
            SELECT jsonb_agg(jsonb_build_object(
                'type', c.type, 'settings', c.settings_json
            ) ORDER BY c.display_order, c.id) AS components
            FROM curriculum.components c
            WHERE c.module_catalogue_id = w.module_catalogue_id AND c.week_id = w.id
              AND c.deleted_at IS NULL AND NOT coalesce(c.is_programme_deleted, false)
              AND lower(replace(c.type, '-', '_')) = 'live_session'
        ) live ON true
        WHERE w.module_catalogue_id = b.module_id
          AND w.deleted_at IS NULL AND NOT coalesce(w.is_programme_deleted, false)) AS weeks,
       (SELECT jsonb_agg(to_jsonb(h)) FROM holidays h) AS holidays
FROM by_module b
JOIN curriculum.modules m ON m.module_catalogue_id = b.module_id
LEFT JOIN curriculum.groups g ON g.group_id = m.group_id
    AND g.deleted_at IS NULL AND NOT coalesce(g.is_programme_deleted, false)
LEFT JOIN curriculum.cohorts co ON co.cohort_id = m.cohort_id
    AND co.deleted_at IS NULL AND NOT coalesce(co.is_programme_deleted, false)
WHERE m.deleted_at IS NULL AND NOT coalesce(m.is_programme_deleted, false)
  AND (nullif(btrim(m.group_id), '') IS NULL OR g.group_id IS NOT NULL)
"""


def _decoded(value):
    return json.loads(value) if isinstance(value, str) else value


def _session_key(row):
    return row.get('module_catalogue_id'), row.get('native_occurrence_id') or row.get('occurrence_id')


def _candidate(row):
    module_id, occurrence_id = _session_key(row)
    return (
        module_id and occurrence_id and row.get('source') == 'microsoft-teams'
        and row.get('occurrence_status') == 'scheduled'
        and row.get('attendance_status') in {'upcoming', 'pending', 'in_progress', 'unmarked'}
        and row.get('effective_attendance_status') in {None, '', 'pending', 'unmarked'}
        and row.get('effective_attendance') is None
        and row.get('attendance_source_occurrence_id') in {None, '', occurrence_id}
        and not any(row.get(field) for field in (
            'attendance_report_id', 'attendance_confirmed', 'attended', 'attended_seconds',
            'resolved_attendance_status', 'attendance_basis', 'catchup_completed', 'title_adjusted', 'excused',
            'has_legacy_register_entry',
        ))
    )


def _authored_session(occurrence, day, closed_ids, weeks):
    for week in weeks:
        for component in week['components']:
            settings = _decoded(component.get('settings')) or {}
            if not isinstance(settings, dict):
                raise ValueError('Invalid live-session settings')
            legacy = _decoded(settings.get('legacySettings')) or {}
            if not isinstance(legacy, dict):
                raise ValueError('Invalid legacy live-session settings')
            series_and_number_match = (
                settings.get('teamsLiveSessionId') == occurrence['live_session_id']
                and str(settings.get('teamsSessionNumber')) == str(occurrence['session_number'])
            )
            if (week['id'] in closed_ids or settings.get('sessionScheduleWeekId') in closed_ids
                    or day == settings.get('sessionDate')
                    or occurrence['id'] in (settings.get('teamsOccurrenceId'), legacy.get('teamsOccurrenceId'))
                    or series_and_number_match):
                return True
    return False


def _excluded_occurrences(occurrences, module, group, cohort, weeks, official_holidays):
    from curriculum_api import views as curriculum

    own_policy = read_policy(module)
    policy = own_policy if own_policy is not None else read_policy(cohort)
    if not weeks or not module.get('start_date') or (policy and policy['country'] != 'GB'):
        return set()
    if own_policy is None and (not cohort or not module.get('cohort_id')):
        return set()
    holidays = apply_holiday_choices(policy, official_holidays)
    if own_policy is None:
        excluded_holiday_ids = _decoded(cohort.get('excluded_holiday_ids')) or []
        if not isinstance(excluded_holiday_ids, list):
            raise ValueError('Invalid cohort holiday selection')
        holidays = curriculum.scheduling_holidays_from(
            holidays, cohort.get('start_date'), excluded_holiday_ids,
        )
    if not holidays:
        return set()

    delivery = curriculum.module_delivery_row(module, group)
    if not (curriculum.module_weekly_schedule(delivery) or curriculum.parse_delivery_days(delivery.get('session_week_day'))):
        return set()
    plan = curriculum.module_delivery_session_plan(
        delivery, 0, curriculum.parse_date(delivery['start_date']), holidays,
        week_count=max(len(weeks), curriculum.module_stored_week_count(module)),
        holidays_resolved=True, include_reading_week_exceptions=False,
    )
    slots_by_date = defaultdict(set)
    for slot in plan.get('slots', []):
        slots_by_date[slot['date']].add(slot['weekNumber'])
    closures = {week['weekNumber']: week for week in plan.get('closedWeeks', [])}
    excluded = set()
    for occurrence in occurrences:
        zone = occurrence['timezone'] or 'Europe/London'
        local_zone = ZoneInfo(TIMEZONE_ALIASES.get(zone, zone))
        start = datetime.fromisoformat(occurrence['scheduled_start'])
        if start.tzinfo is None:
            start = start.replace(tzinfo=timezone.utc)
        day = start.astimezone(local_zone).date().isoformat()
        week_numbers = slots_by_date.get(day, set())
        if len(week_numbers) != 1:
            continue
        closure = closures.get(next(iter(week_numbers)))
        if closure is None or not closure['startDate'] <= day <= closure['endDate']:
            continue
        week_ids = closed_week_ids(delivery, weeks, {**plan, 'closedWeeks': [closure]})
        if len(week_ids) == 1 and not _authored_session(occurrence, day, week_ids, weeks):
            excluded.add((module['module_catalogue_id'], occurrence['id']))
    return excluded


@reuse_weekly_read
def _read_holiday_exclusions(candidates):
    modules, occurrences = zip(*candidates)
    try:
        with connections['enrolment'].cursor() as cursor:
            cursor.execute(HOLIDAY_CONTEXT_SQL, [list(modules), list(occurrences)])
            contexts = cursor.fetchall()
    except DatabaseError:
        logger.warning('Curriculum holiday context unavailable for learner attendance.', exc_info=True)
        return set()

    excluded = set()
    for context in contexts:
        try:
            excluded.update(_excluded_occurrences(*map(_decoded, context)))
        except (KeyError, TypeError, ValueError, ZoneInfoNotFoundError):
            logger.warning('Could not resolve the curriculum holiday plan for attendance.', exc_info=True)
    return excluded


def exclude_holiday_occurrences(rows):
    """Drop only unresolved lectures in an unambiguous closed teaching slot."""
    candidates = tuple(sorted({_session_key(row) for row in rows if _candidate(row)}))
    if not candidates:
        return rows
    excluded = _read_holiday_exclusions(candidates)
    return [row for row in rows if not (_candidate(row) and _session_key(row) in excluded)]
