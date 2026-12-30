"""Apply a saved module tutor change through the staff-only, people-only calendar path."""
import json
import logging
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from django.core.validators import validate_email

from .teams_calendar_checks import utc_datetime
from .teams_endpoint_guard import teams_staff_required
from .teams_meeting_options_policy import stored_email_list
from .teams_presenter_roles import presenter_co_organizers

log = logging.getLogger(__name__)


def roles(roster, owner, old, new, replace):
    """Only the two directory identities can change. Never infer a manual role."""
    owner, old, new = (str(value or '').strip().casefold() for value in (owner, old, new))
    validate_email(new)
    if replace:
        validate_email(old)
    remove = {old} if replace and old not in (new, owner) else set()
    updated = {key: [mail for mail in roster[key] if mail.casefold() not in remove]
               for key in ('attendees', 'presenters', 'coOrganizers')}
    if new != owner:
        for key in ('presenters', 'coOrganizers'):
            if new not in updated[key]:
                updated[key].append(new)
    # A legacy presenter may not have room-management permission. The ordinary
    # editor promotes all presenters together. Such a change needs staff review.
    if set(presenter_co_organizers(updated['presenters'], updated['coOrganizers'], owner)) != set(updated['coOrganizers']):
        raise ValueError('Existing room roles need review.')
    elevated = {*updated['presenters'], *updated['coOrganizers'], owner}
    updated['attendees'] = [mail for mail in updated['attendees'] if mail not in elevated]
    return updated


def make_payload(series, change, settings):
    from . import views as v
    from .teams_people_refresh import calendar_reader, read_people
    module_id, previous, current, replace = change
    if (series.get('status') != 'active' or series.get('module_catalogue_id') != module_id
            or series.get('meeting_type') == 'linked-external' or not series.get('organizer_email')):
        raise ValueError('Calendar ownership changed.')
    rows = v.saved_live_session_occurrences(series['id'])
    slots = []
    for row in rows:
        if row.get('status') in ('deleted', 'cancelled', 'superseded'):
            continue
        begin, end = utc_datetime(row['scheduled_start']), utc_datetime(row['scheduled_end'])
        slots.append({'sessionNumber': row['session_number'], 'startDateTimeUtc': begin.isoformat(),
                      'durationMinutes': int((end-begin).total_seconds()/60)})
    if not slots:
        raise ValueError('Missing calendar dates.')
    slots.sort(key=lambda item: item['startDateTimeUtc'])
    if utc_datetime(slots[-1]['startDateTimeUtc']) <= datetime.now(timezone.utc):
        return None
    with calendar_reader() as read:
        roster = read_people(series, read)
    # A directory change is not an instruction to clear a manual room role.
    # Never reinstate a role removed in Teams without an explicit roster review.
    exempt = {series['organizer_email'].strip().casefold()}
    if replace:
        exempt.add(previous)
    for column, key in (('co_organizers', 'coOrganizers'), ('presenters', 'presenters')):
        missing = set(stored_email_list(series.get(column))) - exempt - set(roster[key])
        if missing:
            raise ValueError('The saved room roles differ from Teams. Review the roster first.')
    wanted = roles(roster, series['organizer_email'], previous, current, replace)
    saved = v.authoring_module_exists(module_id)
    if not saved or (saved.get('tutor_email') or '').strip().casefold() != current:
        raise ValueError('The assignment changed during verification.')
    start = utc_datetime(slots[0]['startDateTimeUtc'])
    local = start.astimezone(ZoneInfo(v.graph_timezone_iana(settings))).replace(tzinfo=None)
    return {**wanted, 'peopleOnly': True, 'invitationsOnly': True, 'notifyAttendees': False,
            'localStartDateTime': local.isoformat(), 'startDateTimeUtc': start.isoformat(),
            'durationMinutes': slots[0]['durationMinutes'], 'scheduledOccurrences': slots,
            'eventId': series.get('graph_event_id')}


def sync(request, module_id, before, saved, mode):
    """The module already committed. A partial provider outcome must stay visible."""
    from . import views as v
    result = {'updated': 0, 'needsReview': 0}
    try:
        if not saved or not before:
            return {'updated': 0, 'needsReview': 1}
        previous = (before.get('tutor_email') or '').strip().casefold()
        current = (saved.get('tutor_email') or '').strip().casefold()
        if current == previous and (current or saved.get('tutor_name') == before.get('tutor_name')):
            return result
        series = v.authoring_fetch_all(v.LIVE_SESSIONS_TABLE,
            'module_catalogue_id = %s and status = %s', [module_id, 'active'])
        apply = teams_staff_required(v.curriculum_teams_meeting_schedule)
        for row in series:
            try:
                response = apply(request, row['id'], tutor_change=(module_id, previous, current, mode == 'replace'))
                body = json.loads(response.content)
                if (response.status_code != 200 or body.get('partial') or body.get('optionsPending')
                        or body.get('optionsApplied') is False or not (body.get('updated') or body.get('skipped'))):
                    result['needsReview'] += 1
                elif body.get('updated'):
                    result['updated'] += 1
            except Exception as exc:
                log.warning('Teams tutor update needs review (%s).', type(exc).__name__)
                result['needsReview'] += 1
    except Exception as exc:
        log.warning('Tutor calendar lookup needs review (%s).', type(exc).__name__)
        result['needsReview'] += 1
    return result
