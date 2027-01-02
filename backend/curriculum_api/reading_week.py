"""One staff decision for one dated Live component. No Microsoft writes."""
import json
import logging
from collections import Counter
from datetime import datetime, timezone

from django.core import signing

from .component_schedule import clean_str, parse_json_value
from .week_visibility import visible_child_sql

logger = logging.getLogger(__name__)
APPROVAL = 'readingWeekApproval'
REQUEST = 'readingWeekRequest'


def _scope(module, week, component, day):
    return [clean_str(module.get(key)) for key in ('module_catalogue_id', 'cohort_id', 'group_id')] + [
        str(week), str(component), day]


def _signer():
    return signing.Signer(salt='curriculum.reading-week.v1')


def _settings(row):
    value = parse_json_value(row.get('settings_json', row.get('settings')), {})
    return value if isinstance(value, dict) else {}


def verified(module, row):
    settings = _settings(row)
    token = settings.get(APPROVAL)
    if not isinstance(token, str) or not token or row.get('deleted_at'):
        return None
    try:
        decision = json.loads(_signer().unsign(token))
    except (ValueError, signing.BadSignature):
        return None
    day = clean_str(settings.get('sessionDate'))
    if (day and isinstance(decision, dict) and row.get('week_id') and row.get('id')
            and decision.get('scope') == _scope(module, row['week_id'], row['id'], day)):
        return decision
    return None


def _account(request):
    from login.sessions import authenticate_request
    from .teams_endpoint_guard import TEAMS_STAFF_ROLES
    account = authenticate_request(request) if request is not None else None
    if account is None or account.role not in TEAMS_STAFF_ROLES:
        refuse('Only authorised staff can approve or withdraw a reading week session.')
    return str(account.id)


def refuse(message):
    from . import views as v
    raise v.ModuleAuthoringValidationError([{'path': 'weekStructure', 'message': message}])


def available(plan, day):
    if not day:
        return None
    window = next((w for w in plan.get('closedWeeks', []) if w['startDate'] <= day <= w['endDate']), None)
    if not window or any(h.get('startDate', '') <= day <= (h.get('endDate') or h.get('startDate', ''))
                         for h in window.get('holidays', [])):
        return None
    return next((slot for slot in plan.get('slots', []) if slot.get('date') == day
                 and slot.get('weekNumber') == window['weekNumber']), None)


def _booked(settings):
    return any(settings.get(k) for k in ('teamsOccurrenceId', 'teamsEventId', 'extraTeamsMeetingUrl',
                                         'teamsLiveSessionId', 'teamsMeetingUrl', 'liveSessionUrl',
                                         'liveSessionLinkOverride', 'teamsSessionNumber'))


def authorise(module, weeks, plan, closed, stored, request):
    """Never derive approval from a copy, a title, an incoming proof or an old date."""
    from . import views as v
    from .live_holiday_policy import closed_week_ids
    allowed = set()
    dates = Counter(clean_str((item.get('settings') or {}).get('sessionDate'))
                    for week in weeks for item in week.get('components') or []
                    if v.stored_component_type(item.get('type')) == 'live_session')
    present = set()
    for week in weeks:
        for item in week.get('components') or []:
            if v.stored_component_type(item.get('type')) != 'live_session':
                continue
            cid = str(item.get('id') or '')
            wid = str(week.get('id') or '')
            present.add(cid)
            settings = item.get('settings') or {}
            pending = settings.pop(REQUEST, '')
            settings.pop(APPROVAL, None)
            old = stored.get(cid, {})
            original = _settings(old)
            if not pending and not original.get(APPROVAL):
                continue
            day = clean_str(settings.get('sessionDate'))
            existing = verified(module, old)
            if existing and existing['scope'] == _scope(module, wid, cid, day) and not pending:
                if settings.get('sessionScheduleWeekId') or dates[day] > 1:
                    refuse('Keep the exceptional session on its own approved delivery date.')
                window = next((w for w in plan.get('closedWeeks', [])
                               if w['startDate'] <= day <= w['endDate']), None)
                if window and wid not in closed_week_ids(module, weeks, {**plan, 'closedWeeks': [window]}):
                    refuse('The approved week changed. Review the exception before saving.')
                settings[APPROVAL] = original[APPROVAL]
                allowed.add(cid)
                continue
            if not pending:
                refuse('The approved date, group or week changed. Review the exceptional session before saving.')
            actor = _account(request)
            slot = available(plan, day)
            if (not cid or not wid or pending != cid or wid not in closed or not slot
                    or dates[day] > 1 or _booked(original) or _booked(settings)
                    or wid.startswith('__holiday_week_')
                    or settings.get('sessionScheduleWeekId')
                    or not module.get('module_catalogue_id')):
                refuse('Choose an available teaching day in this reading week. A holiday or booked session cannot be overridden.')
            window = next(w for w in plan['closedWeeks'] if w['weekNumber'] == slot['weekNumber'])
            if wid not in closed_week_ids(module, weeks, {**plan, 'closedWeeks': [window]}):
                refuse('The delivery week has changed. Reopen the schedule and confirm the date again.')
            from .delivery_calendar import date_non_delivery_reason
            reason = date_non_delivery_reason(day, module)
            if reason:
                refuse(reason)
            group = v.fetch_group_row(module['group_id']) if module.get('group_id') else None
            start, _, minutes = v.module_session_clock(module, group, session_date=day)
            decision = {'scope': _scope(module, wid, cid, day), 'by': actor,
                        'at': datetime.now(timezone.utc).isoformat()}
            settings.update(sessionTime=start, durationMinutes=minutes, sessionDay=slot['day'],
                            sessionDateTimeUtc=v.calendar_clock_to_utc_iso(day, start, settings.get('sessionTimeZone')),
                            teamsMeetingScope='main')
            settings[APPROVAL] = _signer().sign(json.dumps(decision, separators=(',', ':')))
            allowed.add(cid)
    for cid, row in stored.items():
        if cid in present:
            continue
        original = _settings(row)
        if not original.get(APPROVAL):
            continue
        if _booked(original):
            refuse('Review the booked Teams meeting before withdrawing this exception. No invitation was cancelled.')
        actor = _account(request)
        v.transaction.on_commit(lambda cid=cid, actor=actor: logger.info(
            'Reading week exception withdrawn component=%s account=%s', cid, actor))
    return allowed


def validate_links(module, weeks, stored):
    """A rejected Live must never leave a new dangling reference. Preserve unrelated legacy rows."""
    live = {str(c.get('id')) for week in weeks for c in week.get('components') or []
            if c.get('type') in ('live_session', 'live-session')}
    rows = {str(row.get('id')): row for row in stored if not row.get('deleted_at')}
    for week in weeks:
        for item in week.get('components') or []:
            if item.get('type') not in ('recording-placeholder', 'recording_placeholder'):
                continue
            settings = item.get('settings') or {}
            target = clean_str(settings.get('linkedLiveSessionComponentId'))
            if not target or target in live or clean_str(settings.get('linkedLiveSessionModuleId')) not in (
                    '', module.get('module_catalogue_id')):
                continue
            row = rows.get(str(item.get('id')), {})
            previous = _settings(row)
            if target not in rows and target == previous.get('linkedLiveSessionComponentId'):
                continue
            refuse('The linked live session is missing. Choose a permitted date or explicitly unlink the recording.')


def approved_days(module, plan):
    """Only persisted, correctly scoped decisions can open a date to Teams."""
    from . import views as v
    mid = module.get('module_catalogue_id')
    if not mid or not plan.get('closedWeeks'):
        return {}
    rows = v.authoring_fetch_all(v.AUTHORING_COMPONENTS_TABLE,
        "module_catalogue_id = %s AND lower(replace(type, '-', '_')) = 'live_session' AND "
        + visible_child_sql('components') + " " +
        "AND COALESCE(settings_json::jsonb->>'readingWeekApproval','') <> ''", [mid],
        columns=['id', 'week_id', 'settings_json'], ensure_tables=False)
    result = {}
    for row in rows:
        decision = verified(module, row)
        if decision:
            day = decision['scope'][-1]
            if available(plan, day):
                result[day] = row['id']
    return result


def project_calendar_exceptions(module, plan):
    """Expose confirmed teaching dates without opening the rest of a study week."""
    from . import views as v
    if not plan.get('closedWeeks') or not isinstance(plan.get('weeks'), list):
        return plan
    days = approved_days(module, plan)
    if not days:
        return plan
    sessions = plan['sessions']
    number = max((s['sessionNumber'] for s in sessions), default=0)
    for slot in plan['slots']:
        day = slot['date']
        if day not in days or slot['type'] != 'reading-week':
            continue
        number += 1
        start, end, minutes = v.module_session_clock(module, session_date=day)
        slot.update(type='live-session', sessionNumber=number, cause='reading-week-exception')
        sessions.append(dict(date=day, day=slot['day'], weekNumber=slot['weekNumber'],
                             sessionNumber=number, slotDate=day, slotDay=slot['day'],
                             startTime=start, endTime=end, durationMinutes=minutes,
                             skippedHolidays=[], componentId=days[day]))
    sessions.sort(key=lambda item: item['date'])
    if sessions:
        plan['finalEndDate'] = sessions[-1]['date']
    return plan
