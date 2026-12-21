"""Curriculum live sessions on a coach's timetable."""

from coach_api.directory.infrastructure.staff import fetch_official_assigned_groups
from coach_api.directory.infrastructure.staff import staff_assignment_match_key
from coach_api.shared.domain.dates import parse_date_value
from coach_api.shared.domain.dates import parse_time_value
from coach_api.shared.domain.values import clean_text
from coach_api.shared.domain.values import normalize_email
from coach_api.timetable.domain.events import TIMETABLE_DEFAULT_DURATION_MINUTES
from curriculum_api.catalogue.infrastructure.database_reads import AUTHORING_COMPONENTS_TABLE
from curriculum_api.catalogue.infrastructure.database_reads import AUTHORING_MODULES_TABLE
from curriculum_api.catalogue.infrastructure.database_reads import AUTHORING_WEEKS_TABLE
from curriculum_api.meetings.domain.read_contracts import LIVE_SESSIONS_TABLE
from curriculum_api.meetings.domain.read_contracts import LIVE_SESSION_OCCURRENCES_TABLE
from curriculum_api.catalogue.domain.content_values import active_component_rows
from curriculum_api.catalogue.domain.archive_policy import active_week_rows
from curriculum_api.catalogue.domain.delivery_identity import actual_cohort_identity
from curriculum_api.catalogue.domain.delivery_identity import actual_group_identity
from curriculum_api.catalogue.infrastructure.authoring_runtime import authoring_fetch_all
from curriculum_api.catalogue.infrastructure.structure_runtime import authoring_modules_as_training_rows
from curriculum_api.catalogue.infrastructure.cohort_calendar_composition import cohort_selected_holidays_by_cohort
from curriculum_api.catalogue.domain.delivery_values import delivery_days_per_week
from curriculum_api.catalogue.infrastructure.catalogue_sources import get_program_config_rows
from curriculum_api.catalogue.domain.delivery_values import is_operational_training_row
from curriculum_api.catalogue.domain.values import parse_int
from curriculum_api.catalogue.domain.programme_values import program_config_by_id
from curriculum_api.catalogue.domain.programme_identity import programme_identity
from curriculum_api.catalogue.domain.delivery_pattern import schedule_time_parts
from datetime import date
from datetime import datetime
from datetime import timezone as datetime_timezone
from django.db import DatabaseError
from django.db.models.functions import Lower
from django.db.models.functions import Trim
from django.utils import timezone
from learner_api.constants import ACCESS_COACH
from learner_api.models import StaffUser


def build_live_session_calendar_event(
    row: dict,
    session: dict,
    *,
    programme: str,
    cohort: str,
    group: str,
    owner_email: str,
    owner_name: str,
    week_title: str | None = None,
    tracked_occurrence: dict | None = None,
    tracked_series: dict | None = None,
    component_meeting_link: str = "",
) -> dict:
    tracked_occurrence = tracked_occurrence or {}
    tracked_series = tracked_series or {}
    tracked_start = tracked_occurrence.get("scheduled_start")
    from curriculum_api.live_session_delivery import aware
    from curriculum_api.session_component_identity import TIMEZONE_ALIASES
    from zoneinfo import ZoneInfo
    zone_name = clean_text(tracked_series.get('timezone')) or timezone.get_default_timezone_name()
    zone = ZoneInfo(TIMEZONE_ALIASES.get(zone_name, zone_name))
    local_start = aware(tracked_start)
    local_start = local_start.astimezone(zone) if local_start else None
    def export_instant(value):
        if not isinstance(value, datetime):
            return None
        # Occurrence columns store UTC; legacy naive values use that same contract.
        return value.replace(tzinfo=value.tzinfo or datetime_timezone.utc).astimezone(datetime_timezone.utc).isoformat()
    event_date = local_start.date().isoformat() if local_start else session["date"]
    session_date = date.fromisoformat(event_date)
    module_name = clean_text(row.get("module_name")) or "Live Session"
    session_title = f"{module_name} — {week_title}" if week_title else f"{module_name} — Week {session['sessionNumber']}"

    schedule_value = clean_text(row.get("session_week_day"))
    fallback_start_text, fallback_end_text = schedule_time_parts(schedule_value)
    start_hour, end_hour, time_label, duration_minutes, is_time_estimated = 9, 10, "Time TBC", TIMETABLE_DEFAULT_DURATION_MINUTES, True
    start_time = parse_time_value(row.get("session_start_time") or fallback_start_text)
    end_time = parse_time_value(row.get("session_end_time") or fallback_end_text)
    if start_time:
        start_hour = start_time.hour + start_time.minute / 60
        is_time_estimated = False
        if end_time:
            end_hour = end_time.hour + end_time.minute / 60
            duration_minutes = max(15, round((end_hour - start_hour) * 60))
        else:
            end_hour = start_hour + duration_minutes / 60
        time_label = f'{start_time.strftime("%H:%M")} - {end_time.strftime("%H:%M")}' if end_time else start_time.strftime("%H:%M")

    tracked_end = aware(tracked_occurrence.get('scheduled_end'))
    if local_start and tracked_end and tracked_end > local_start:
        duration_minutes = (tracked_end - local_start).total_seconds() / 60
        start_hour = local_start.hour + local_start.minute / 60
        end_hour = start_hour + duration_minutes / 60
        time_label = f'{local_start:%H:%M} - {tracked_end.astimezone(zone):%H:%M}'
        is_time_estimated = False

    meeting_link = (
        clean_text(tracked_occurrence.get("join_url"))
        or clean_text(tracked_series.get("join_url"))
        or clean_text(tracked_series.get("web_link"))
        or clean_text(component_meeting_link)
    )

    return {
        "eventKey": f'live-session-{row.get("id")}-{session["sessionNumber"]}',
        "id": f'live-session-{row.get("id")}-{session["sessionNumber"]}',
        # The Teams occurrence this slot is tracked by, when one exists; read by
        # live_session_outcomes to show whether the session was attended.
        "occurrenceId": clean_text(tracked_occurrence.get("id")) or None,
        "timeZone": clean_text(tracked_series.get("timezone")) or timezone.get_default_timezone_name(),
        "startsAt": export_instant(tracked_start),
        "endsAt": export_instant(tracked_occurrence.get("scheduled_end")),
        "ownerEmail": owner_email,
        "ownerName": owner_name,
        "learnerId": "",
        "learner": f'{cohort} · {group}' if cohort and group else (group or cohort or module_name),
        "email": None,
        "programme": programme or "--",
        "cohort": cohort or "--",
        "group": group or "--",
        "module": module_name,
        "tutor": clean_text(row.get("Tutor_name")) or "Unassigned",
        "schedule": schedule_value,
        "source": "live-session",
        "sequence": session["sessionNumber"],
        "title": session_title,
        "type": "live-session",
        "targetDate": event_date,
        "date": event_date,
        "year": session_date.year,
        "month": session_date.month - 1,
        "dayOfMonth": session_date.day,
        "dayOfWeek": session_date.weekday(),
        "startHour": start_hour,
        "endHour": end_hour,
        "durationMinutes": duration_minutes,
        "timeLabel": time_label,
        "isTimeEstimated": is_time_estimated,
        "priority": "normal",
        "status": clean_text(tracked_occurrence.get("status")).lower() or "scheduled",
        "sourceStatus": clean_text(tracked_occurrence.get("status")).title() or "Scheduled",
        "meetingProvider": clean_text(tracked_series.get("provider")) or ("Microsoft Teams" if meeting_link else ""),
        "meetingLink": meeting_link,
        "graphWebLink": clean_text(tracked_series.get("web_link")),
        "platform": "Microsoft Teams" if meeting_link else "LMS",
        "location": "Microsoft Teams" if meeting_link else "--",
        "notes": f'{session_title}.',
        "rawPlanned": event_date,
        "rawStatus": clean_text(tracked_occurrence.get("status")).title() or "Scheduled",
    }


def coach_has_live_session_access(owner_email: str) -> bool:
    """Keep the primary-Coach live-session rule using the Coach profile grant."""
    from coach_api.identities import coach_for_email
    try:
        coach = coach_for_email(owner_email) if normalize_email(owner_email) else None
        return bool(coach and coach.directory_visible)
    except DatabaseError:
        return False


def live_session_matches_assigned_group(
    *,
    programme: str,
    cohort: str,
    group: str,
    assigned_groups: list[dict],
    programme_id: str = "",
    cohort_id: str = "",
    group_id: str = "",
) -> bool:
    """Return whether a curriculum live-session row belongs on this coach calendar.

    MCM/PR ownership comes from the learner caseload. Live sessions are
    curriculum-owned, so they must be limited to the groups officially assigned
    to the coach in curriculum.groups. Prefer stable ids where present, then
    fall back to normalized programme/cohort/group names for older rows.
    """
    if not assigned_groups:
        return False

    programme_key = staff_assignment_match_key(programme)
    cohort_key = staff_assignment_match_key(cohort)
    group_key = staff_assignment_match_key(group)
    programme_id_key = staff_assignment_match_key(programme_id)
    cohort_id_key = staff_assignment_match_key(cohort_id)
    group_id_key = staff_assignment_match_key(group_id)

    for assigned in assigned_groups:
        assigned_group_id_key = staff_assignment_match_key(assigned.get("id"))
        assigned_cohort_id_key = staff_assignment_match_key(assigned.get("cohortId"))
        assigned_programme_id_key = staff_assignment_match_key(assigned.get("programmeId"))
        assigned_group_key = staff_assignment_match_key(assigned.get("name"))
        assigned_cohort_key = staff_assignment_match_key(assigned.get("cohort"))
        assigned_programme_key = staff_assignment_match_key(assigned.get("programme"))

        if group_id_key and assigned_group_id_key and group_id_key == assigned_group_id_key:
            return True

        group_matches = bool(group_key and assigned_group_key and group_key == assigned_group_key)
        if not group_matches:
            continue

        cohort_matches = (
            bool(cohort_id_key and assigned_cohort_id_key and cohort_id_key == assigned_cohort_id_key)
            or bool(cohort_key and assigned_cohort_key and cohort_key == assigned_cohort_key)
            or not (cohort_id_key or cohort_key or assigned_cohort_id_key or assigned_cohort_key)
        )
        programme_matches = (
            bool(programme_id_key and assigned_programme_id_key and programme_id_key == assigned_programme_id_key)
            or bool(programme_key and assigned_programme_key and programme_key == assigned_programme_key)
            or not (programme_id_key or programme_key or assigned_programme_id_key or assigned_programme_key)
        )
        if cohort_matches and programme_matches:
            return True

    return False


def live_session_matches_curriculum_scope(
    *,
    programme: str,
    cohort: str,
    group: str,
    programme_id: str = "",
    cohort_id: str = "",
    group_id: str = "",
    learner_programme: str = "",
    learner_cohort: str = "",
    learner_group: str = "",
    learner_programme_id: str = "",
    learner_cohort_id: str = "",
    learner_group_id: str = "",
) -> bool:
    """Whether a curriculum live session belongs to one learner's placement.

    Learner-facing live sessions are curriculum-owned: the gate is the
    learner's programme/cohort/group allocation, not the coach assigned to them.
    Prefer stable ids, falling back to names for older rows.
    """
    learner_group_id_key = staff_assignment_match_key(learner_group_id)
    learner_group_key = staff_assignment_match_key(learner_group)
    if not (learner_group_id_key or learner_group_key):
        return False

    group_id_key = staff_assignment_match_key(group_id)
    group_key = staff_assignment_match_key(group)
    if learner_group_id_key and group_id_key:
        group_matches = learner_group_id_key == group_id_key
    else:
        group_matches = bool(learner_group_key and group_key and learner_group_key == group_key)
    if not group_matches:
        return False

    learner_cohort_id_key = staff_assignment_match_key(learner_cohort_id)
    learner_cohort_key = staff_assignment_match_key(learner_cohort)
    cohort_id_key = staff_assignment_match_key(cohort_id)
    cohort_key = staff_assignment_match_key(cohort)
    cohort_matches = (
        bool(learner_cohort_id_key and cohort_id_key and learner_cohort_id_key == cohort_id_key)
        or bool(learner_cohort_key and cohort_key and learner_cohort_key == cohort_key)
        or not (learner_cohort_id_key or learner_cohort_key or cohort_id_key or cohort_key)
    )
    if not cohort_matches:
        return False

    learner_programme_id_key = staff_assignment_match_key(learner_programme_id)
    learner_programme_key = staff_assignment_match_key(learner_programme)
    programme_id_key = staff_assignment_match_key(programme_id)
    programme_key = staff_assignment_match_key(programme)
    return (
        bool(learner_programme_id_key and programme_id_key and learner_programme_id_key == programme_id_key)
        or bool(learner_programme_key and programme_key and learner_programme_key == programme_key)
        or not (learner_programme_id_key or learner_programme_key or programme_id_key or programme_key)
    )


def fetch_cohort_selected_holidays(cohort_id: str) -> list[dict]:
    """The holidays that apply to a cohort: the bank holidays inside its dates.

    Curriculum owns the rule (``cohort_selected_holidays_by_cohort``) and this
    calls it rather than restating it, because the coach's calendar has to land
    on the same dates the cohort's own generator planned. It used to read the
    cohort's ``selected_holidays`` column instead -- a cache of what a ticked
    selection resolved to, against a holiday table curriculum no longer reads.
    """
    return cohort_selected_holidays_by_cohort([cohort_id]).get(clean_text(cohort_id)) or []


def collect_live_session_events(
    owner_email: str,
    owner_name: str,
    *,
    start_date: date | None = None,
    end_date: date | None = None,
    require_coach_access: bool = True,
    learner_scope: dict | None = None,
    learner_module_ids: list[str] | None = None,
    include_past: bool = False,
) -> list[dict]:
    from curriculum_api.live_session_delivery import authored_calendar_slots, has_identity, settings_dict
    if require_coach_access and not coach_has_live_session_access(owner_email):
        return []

    assigned_groups = fetch_official_assigned_groups(owner_email, owner_name) if require_coach_access else []
    if require_coach_access and not assigned_groups:
        return []

    program_configs_by_id = program_config_by_id(get_program_config_rows())
    # Resolve the caller's delivery scope before reading weeks or Teams rows.
    # The training-row adapter retains legacy group/name matching; child reads
    # then use only the verified module IDs, not the whole authoring catalogue.
    scoped_training_rows = []
    for row in authoring_modules_as_training_rows(ensure_tables=False):
        if not is_operational_training_row(row) or not clean_text(row.get("module_name")):
            continue
        identity = programme_identity(row, program_configs_by_id)
        programme = identity["name"]
        cohort = actual_cohort_identity(row, programme)
        if not cohort:
            continue
        group = actual_group_identity(row, cohort["id"])
        if not group:
            continue
        if learner_module_ids is not None:
            if clean_text(row.get("_meta", {}).get("module_catalogue_id")) not in learner_module_ids:
                continue
        elif learner_scope is not None:
            if not live_session_matches_curriculum_scope(
                programme=programme, cohort=cohort["name"], group=group["name"],
                programme_id=clean_text(identity.get("sourceId")), cohort_id=cohort["id"], group_id=group["id"],
                learner_programme=clean_text(learner_scope.get("programme")),
                learner_cohort=clean_text(learner_scope.get("cohort")),
                learner_group=clean_text(learner_scope.get("group")),
                learner_programme_id=clean_text(learner_scope.get("programme_id")),
                learner_cohort_id=clean_text(learner_scope.get("cohort_id")),
                learner_group_id=clean_text(learner_scope.get("group_id")),
            ):
                continue
        elif not live_session_matches_assigned_group(
            programme=programme, cohort=cohort["name"], group=group["name"],
            assigned_groups=assigned_groups, programme_id=clean_text(identity.get("sourceId")),
            cohort_id=cohort["id"], group_id=group["id"],
        ):
            continue
        scoped_training_rows.append((row, programme, cohort, group))
    module_ids = sorted({clean_text(row.get("_meta", {}).get("module_catalogue_id"))
                         for row, _, _, _ in scoped_training_rows} - {""})
    if not module_ids:
        return []
    weeks_by_module: dict[str, list[dict]] = {}
    # Module Builder retains archived/library copies for reuse and audit. They
    # must not participate in the delivery calendar or they shift the mapping
    # from authored weeks to Teams occurrences (for example, Oct 9 can vanish
    # behind an archived copy of an earlier week).
    for week in active_week_rows(
        authoring_fetch_all(
            AUTHORING_WEEKS_TABLE, "module_catalogue_id = ANY(%s)", [module_ids], ensure_tables=False,
            columns=["id", "module_catalogue_id", "week_number", "title", "status", "deleted_at",
                     "is_programme_deleted", "is_deleted", "library_state"],
        )
    ):
        module_catalogue_id = clean_text(week.get("module_catalogue_id"))
        if module_catalogue_id:
            weeks_by_module.setdefault(module_catalogue_id, []).append(week)
    component_links_by_week: dict[str, str] = {}
    live_component_week_ids_by_module: dict[str, set[str]] = {}
    learner_live_components = []
    calendar_components = []
    # columns= is load-bearing, not an optimisation: curriculum.components is
    # ~18k rows / 39MB (mostly settings_json) on a remote database -- a plain
    # select * here alone accounts for the "Timetable is taking too long to
    # load" timeout coaches were hitting (~23s vs ~0.5s narrowed).
    for component in active_component_rows(authoring_fetch_all(
        AUTHORING_COMPONENTS_TABLE,
        # Fetch a superset of the live-session types only. The exact normalized
        # check below still excludes aliases/retired types, without transferring
        # every quiz, assignment and content component to render a calendar.
        "type ilike %s AND module_catalogue_id = ANY(%s)", ["%live_session%", module_ids],
        ensure_tables=False,
        columns=[
            "id", "type", "title", "module_catalogue_id", "week_id", "live_sessions_link",
            "status", "deleted_at", "is_programme_deleted", "library_state", "live_session_settings",
        ],
    )):
        if clean_text(component.get("type")).lower().replace("-", "_") != "live_session":
            continue
        calendar_components.append(component)
        if learner_module_ids and component.get("module_catalogue_id") in learner_module_ids:
            learner_live_components.append(component)
        week_id = clean_text(component.get("week_id"))
        module_id = clean_text(component.get("module_catalogue_id"))
        if module_id and week_id:
            live_component_week_ids_by_module.setdefault(module_id, set()).add(week_id)
        meeting_link = clean_text(component.get("live_sessions_link"))
        if week_id and meeting_link:
            component_links_by_week[week_id] = meeting_link
    shared_calendar_slots = {}
    if learner_live_components:
        # Learner assignments may point at a shared module whose Teams records
        # belong to another module. Use the same card-to-occurrence resolver as
        # My Learning; a matching ordinal alone can select the wrong meeting.
        from learner_api.calendar_shared_delivery import read_shared_calendar_slots

        shared_calendar_slots = read_shared_calendar_slots(learner_module_ids, learner_live_components)
    active_series_by_module: dict[str, dict] = {}
    occurrences_by_series_and_number: dict[tuple[str, int], dict] = {}
    active_series, occurrences = [], []
    try:
        active_series = authoring_fetch_all(
            LIVE_SESSIONS_TABLE,
            "status = %s AND module_catalogue_id = ANY(%s)",
            ["active", module_ids],
            "updated_at desc, created_at desc",
            ensure_tables=False,
        )
        for series in active_series:
            module_id = clean_text(series.get("module_catalogue_id"))
            if module_id and module_id not in active_series_by_module:
                active_series_by_module[module_id] = series
        active_series_ids = {clean_text(series.get("id")) for series in active_series}
        occurrences = authoring_fetch_all(
            LIVE_SESSION_OCCURRENCES_TABLE, "live_session_id = ANY(%s)",
            [sorted(active_series_ids)], ensure_tables=False,
        ) if active_series_ids else []
        for occurrence in occurrences:
            series_id = clean_text(occurrence.get("live_session_id"))
            if series_id in active_series_ids:
                occurrences_by_series_and_number[
                    (series_id, parse_int(occurrence.get("session_number"), 0))
                ] = occurrence
    except Exception:
        if any(has_identity(settings_dict(row.get("live_session_settings"))) for row in calendar_components):
            raise
        # Calendar dates still work when legacy databases do not have the
        # Teams tracking tables yet.
        active_series_by_module = {}
        occurrences_by_series_and_number = {}
    today = date.today()

    # A placement supplies a cohort date, but is not itself an authored lecture.
    # Retain legacy explicitly dated module schedules, authored live cards and
    # booked series. Only reject inferred learner slots with none of these.
    undated_unconfigured_modules = set()
    if not require_coach_access:
        component_modules = {clean_text(card.get('module_catalogue_id')) for card in calendar_components}
        fallback_modules = sorted(set(module_ids) - component_modules - set(active_series_by_module))
        if fallback_modules:
            undated_unconfigured_modules = {
                clean_text(module.get('module_catalogue_id'))
                for module in authoring_fetch_all(
                    AUTHORING_MODULES_TABLE, 'module_catalogue_id = ANY(%s)', [fallback_modules],
                    ensure_tables=False, columns=['module_catalogue_id', 'start_date'],
                )
                if not module.get('start_date')
            }

    events: list[dict] = []
    scoped_rows = []
    for row, programme, cohort, group in scoped_training_rows:
        module_start = row.get("start_date")
        if not module_start:
            continue

        module_catalogue_id = clean_text(row.get("_meta", {}).get("module_catalogue_id"))
        if module_catalogue_id in undated_unconfigured_modules:
            continue
        module_weeks = weeks_by_module.get(module_catalogue_id) or []
        # The stored session count leads: this builds a SESSION calendar, and a
        # module delivered Mon+Thu runs two sessions per authored week, so
        # counting week rows showed the coach half its live sessions.
        session_count = parse_int(row.get("sessions_number"), 0) or len(module_weeks)
        if session_count <= 0:
            continue

        scoped_rows.append((row, programme, cohort, group, module_catalogue_id, module_weeks, session_count))

    # Hydrate only the authorized modules, once for the operation. The public
    # Curriculum boundary owns normalized settings, decisions and inheritance.
    from curriculum_api.delivery_calendar import read_module_calendar_context, module_session_plan_for_count

    calendars = {row['module_catalogue_id']: row for row in read_module_calendar_context([
        {**row, 'module_catalogue_id': module_id, 'cohort_id': row.get('_meta', {}).get('cohort_id')}
        for row, _, _, _, module_id, _, _ in scoped_rows
    ])}
    for row, programme, cohort, group, module_catalogue_id, module_weeks, session_count in scoped_rows:
        plan = module_session_plan_for_count(calendars[module_catalogue_id], session_count)

        identity_slots = authored_calendar_slots(
            module_catalogue_id, module_weeks, calendar_components, active_series, occurrences,
            plan,
            delivery_days_per_week(row),
        )
        if identity_slots is not None:
            for slot in identity_slots:
                week, card = slot['week'], slot['component'] or {}
                settings = settings_dict(card.get('live_session_settings'))
                event = build_live_session_calendar_event(
                    row, slot['session'], programme=programme, cohort=cohort['name'], group=group['name'],
                    owner_email=owner_email or clean_text(slot['series'].get('organizer_email')),
                    owner_name=owner_name, week_title=slot['title'] or None,
                    tracked_series=slot['series'], tracked_occurrence=slot['occurrence'],
                    component_meeting_link=clean_text(card.get('live_sessions_link')),
                )
                # Primary series keys remain stable. Additional series and unbooked
                # authored events must not collide with that series' session number.
                if not slot['occurrence'] or not slot['primary']:
                    event['id'] = event['eventKey'] = f"live-session-{row.get('id')}-component-{card.get('id')}"
                    if slot['occurrence'] and not card:
                        event['id'] = event['eventKey'] = f"live-session-{row.get('id')}-occurrence-{slot['occurrence']['id']}"
                override = clean_text(settings.get('liveSessionLinkOverride'))
                if override and not slot['warning']:
                    event['meetingLink'] = override
                if slot['warning']:
                    event['notes'] = slot['warning']
                    if not slot['occurrence']:
                        event['meetingLink'] = ''
                        event['graphWebLink'] = ''
                if str(slot['occurrence'].get('status') or '').lower() in {'cancelled', 'canceled', 'deleted', 'superseded', 'failed'}:
                    event['meetingLink'] = ''
                    event['graphWebLink'] = ''
                if not slot['occurrence']:
                    clock = slot['clock']
                    start = parse_time_value(clock.get('sessionTime'))
                    if start:
                        event['startHour'] = start.hour + start.minute / 60
                        event['durationMinutes'] = parse_int(clock.get('durationMinutes'), event['durationMinutes'])
                        event['endHour'] = event['startHour'] + event['durationMinutes'] / 60
                        end_minutes = round(event['endHour'] * 60)
                        event['timeLabel'] = f"{start:%H:%M} - {(end_minutes // 60) % 24:02d}:{end_minutes % 60:02d}"
                        event['isTimeEstimated'] = False
                    shared_slot = shared_calendar_slots.get(card.get('week_id'))
                    if shared_slot and shared_slot.get('liveSessionUrl'):
                        from learner_api.calendar_shared_delivery import apply_shared_calendar_slot
                        # The assigned module's existing resolver has already
                        # verified this unique shared source, including overrides.
                        event['meetingLink'] = ''
                        event = apply_shared_calendar_slot(event, shared_slot)
                        event['notes'] = f"{event['title']}."
                    # A broken occurrence binding is not a new planned lecture.
                    # Keep the stored card for review, but never invent a date
                    # in the operational learner calendar. A verified shared
                    # occurrence above remains eligible.
                    if plan['warnings'] and not event.get('occurrenceId'):
                        continue
                    if (not require_coach_access and has_identity(settings)
                            and not event.get('occurrenceId')):
                        continue
                if ((not include_past and date.fromisoformat(event['date']) < today)
                        or (start_date and date.fromisoformat(event['date']) < start_date)
                        or (end_date and date.fromisoformat(event['date']) > end_date)):
                    continue
                events.append(event)
            continue

        if plan["warnings"]:
            continue
        ordered_weeks = sorted(module_weeks, key=lambda week: parse_int(week.get("week_number"), 0))
        delivery_days = delivery_days_per_week(row)
        tracked_series = active_series_by_module.get(module_catalogue_id) or {}
        tracked_series_id = clean_text(tracked_series.get("id"))
        live_week_ids = live_component_week_ids_by_module.get(module_catalogue_id) or set()
        has_authored_live_components = bool(live_week_ids)
        planned_live_sessions = []
        planned_week_counts = {}
        for session in plan["sessions"]:
            week_index = (session["weekNumber"] - 1 if calendars[module_catalogue_id].get('week_boundary_mode') == 'calendar'
                          else (session["sessionNumber"] - 1) // delivery_days)
            week = ordered_weeks[week_index] if week_index < len(ordered_weeks) else None
            week_id = clean_text(week.get("id")) if week else ""
            # The authored live components are the authority for which weeks
            # actually have a Teams lecture. A content-only holiday slot has no
            # component and consumes no occurrence; an explicitly authored
            # live session is still included even when its date is flagged as a
            # holiday, preserving the LMS rule that holidays warn rather than
            # silently cancelling authored delivery.
            if has_authored_live_components and week_id not in live_week_ids:
                continue
            planned_live_sessions.append((session, week, week_id))
            planned_week_counts[week_id] = planned_week_counts.get(week_id, 0) + 1

        event_slots = dict(enumerate(planned_live_sessions, start=1))
        # Calendar changes can remove a derived slot, but cannot remove or
        # renumber an already dated occurrence. Keep its previous authored-week
        # association; only unbooked fallback slots use the newly read plan.
        legacy_live_weeks = [week for week in ordered_weeks
                             if not has_authored_live_components or clean_text(week.get('id')) in live_week_ids]
        for (series_id, number), occurrence in occurrences_by_series_and_number.items():
            saved_start = occurrence.get('scheduled_start')
            if series_id != tracked_series_id or number <= 0 or not isinstance(saved_start, datetime):
                continue
            week_index = (number - 1) // delivery_days
            week = legacy_live_weeks[week_index] if week_index < len(legacy_live_weeks) else None
            event_slots[number] = ({'sessionNumber': number, 'date': saved_start.date().isoformat()},
                                   week, clean_text(week.get('id')) if week else '')

        for occurrence_number, (session, week, week_id) in sorted(event_slots.items()):
            session_for_event = {**session, "sessionNumber": occurrence_number}
            tracked_occurrence = occurrences_by_series_and_number.get(
                (tracked_series_id, occurrence_number)
            )
            event = build_live_session_calendar_event(
                row,
                session_for_event,
                programme=programme,
                cohort=cohort["name"],
                group=group["name"],
                owner_email=owner_email or clean_text(tracked_series.get("organizer_email")),
                owner_name=owner_name,
                week_title=clean_text(week.get("title")) if week else None,
                tracked_series=tracked_series,
                tracked_occurrence=tracked_occurrence,
                component_meeting_link=week_id and component_links_by_week.get(week_id, ""),
            )
            shared_slot = shared_calendar_slots.get(week_id)
            if shared_slot and not tracked_series_id and planned_week_counts[week_id] == 1:
                from learner_api.calendar_shared_delivery import apply_shared_calendar_slot

                event = apply_shared_calendar_slot(event, shared_slot)
            if not include_past and date.fromisoformat(event["date"]) < today:
                continue
            events.append(event)

    if start_date or end_date:
        events = [
            event
            for event in events
            if (not start_date or date.fromisoformat(event["date"]) >= start_date)
            and (not end_date or date.fromisoformat(event["date"]) <= end_date)
        ]

    return events


def collect_tracked_live_session_events(
    owner_email: str,
    owner_name: str,
    *,
    start_date: date,
    end_date: date,
) -> list[dict]:
    """Read only already-scheduled live occurrences for the dashboard.

    The full timetable planner expands every authored week and component. That
    is useful on the timetable page, but unnecessarily expensive for the small
    dashboard preview.
    """
    if not coach_has_live_session_access(owner_email):
        return []

    assigned_groups = fetch_official_assigned_groups(owner_email, owner_name)
    if not assigned_groups:
        return []

    module_rows = authoring_fetch_all(AUTHORING_MODULES_TABLE, ensure_tables=False)
    modules_by_id = {
        clean_text(row.get("module_catalogue_id")): row
        for row in module_rows
        if clean_text(row.get("module_catalogue_id"))
        and live_session_matches_assigned_group(
            programme=clean_text(row.get("programme_name")),
            cohort=clean_text(row.get("cohort_name")),
            group=clean_text(row.get("group_name")),
            assigned_groups=assigned_groups,
            programme_id=clean_text(row.get("programme_id") or row.get("program_id")),
            cohort_id=clean_text(row.get("cohort_id")),
            group_id=clean_text(row.get("group_id")),
        )
    }
    if not modules_by_id:
        return []

    active_series = authoring_fetch_all(
        LIVE_SESSIONS_TABLE,
        "status = %s",
        ["active"],
        "updated_at desc, created_at desc",
        ensure_tables=False,
    )
    series_by_id = {
        clean_text(series.get("id")): series
        for series in active_series
        if clean_text(series.get("module_catalogue_id")) in modules_by_id
    }
    if not series_by_id:
        return []

    events = []
    for occurrence in authoring_fetch_all(LIVE_SESSION_OCCURRENCES_TABLE, ensure_tables=False):
        series = series_by_id.get(clean_text(occurrence.get("live_session_id")))
        if not series:
            continue
        scheduled_start = parse_date_value(occurrence.get("scheduled_start"))
        if isinstance(scheduled_start, datetime):
            occurrence_date = scheduled_start.date()
        elif isinstance(scheduled_start, date):
            occurrence_date = scheduled_start
        else:
            continue
        if occurrence_date < start_date or occurrence_date > end_date:
            continue

        module = modules_by_id.get(clean_text(series.get("module_catalogue_id"))) or {}
        session_number = max(1, parse_int(occurrence.get("session_number"), 1))
        tracked_occurrence = {**occurrence, "scheduled_start": scheduled_start}
        events.append(build_live_session_calendar_event(
            {
                "id": module.get("module_catalogue_id"),
                "module_name": module.get("title") or series.get("module_title"),
                "Tutor_name": module.get("tutor_name"),
                "session_week_day": module.get("session_week_day"),
                "session_start_time": module.get("session_start_time"),
                "session_end_time": module.get("session_end_time"),
            },
            {"date": occurrence_date.isoformat(), "sessionNumber": session_number},
            programme=clean_text(module.get("programme_name")),
            cohort=clean_text(module.get("cohort_name")),
            group=clean_text(module.get("group_name")),
            owner_email=owner_email,
            owner_name=owner_name,
            tracked_occurrence=tracked_occurrence,
            tracked_series=series,
        ))
    return events
