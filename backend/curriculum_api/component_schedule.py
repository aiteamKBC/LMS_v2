"""An activity's delivery slot is independent of its content placement."""
import json


def clean_str(value):
    return str(value or '').strip()


def parse_int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def parse_json_value(value, default):
    if isinstance(value, str):
        try:
            return json.loads(value)
        except (TypeError, ValueError):
            return default
    return value if value is not None else default


def normalise_component_type(value):
    return clean_str(value).replace('-', '_').lower()


def component_schedule_slot(settings, week_index, live_index, weeks, slots_by_week):
    if settings.get('readingWeekApproval') and settings.get('sessionDate'):
        day = settings['sessionDate']
        return next((slot for slots in slots_by_week for slot in slots if slot.get('date') == day),
                    {'date': day, 'startTime': settings.get('sessionTime')})
    source_id = clean_str(settings.get('sessionScheduleWeekId'))
    if source_id:
        week_index = next((index for index, week in enumerate(weeks)
                           if clean_str(week.get('id')) == source_id), -1)
        live_index = parse_int(settings.get('sessionScheduleSlot'), 0) - 1
    if week_index < 0 or live_index < 0 or week_index >= len(slots_by_week):
        return {}
    slots = slots_by_week[week_index]
    return slots[live_index] if live_index < len(slots) else {}


def scheduled_live_components(weeks):
    scheduled = {}
    for week_index, week in enumerate(weeks):
        live = [component for component in week.get('components') or []
                if normalise_component_type(component.get('type')) == 'live_session']
        for index, component in enumerate(live):
            settings = parse_json_value(component.get('settings', component.get('settings_json')), {})
            settings = settings if isinstance(settings, dict) else {}
            source = clean_str(settings.get('sessionScheduleWeekId')) or clean_str(week.get('id')) or week_index
            slot = parse_int(settings.get('sessionScheduleSlot'), 0) if settings.get('sessionScheduleWeekId') else index + 1
            scheduled.setdefault(source, []).append((slot, component))
    return {key: [component for _, component in sorted(entries, key=lambda entry: entry[0])]
            for key, entries in scheduled.items()}
