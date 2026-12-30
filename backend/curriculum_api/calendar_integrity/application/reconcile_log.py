"""What a save found missing: the last reconcile's numbers, and recording a new reconcile."""
from __future__ import annotations

from curriculum_api.calendar_integrity.domain.integrity_vocabulary import (
    EVENT_MISSING,
    EVENT_RECONCILED,
)
from curriculum_api.calendar_integrity.domain.meeting_values import minute_key
from curriculum_api.calendar_integrity.domain.missing_occurrences import missing_numbers
from curriculum_api.calendar_integrity.infrastructure.integrity_log import read_events, record_event


def known_missing_numbers(live_session_id):
    """Sessions the last reconcile found missing, so a later save does not re-read them as drift."""
    for event in reversed(read_events([live_session_id], limit=200)):
        if event.get('event_type') == EVENT_RECONCILED:
            return missing_numbers((event.get('detail') or {}).get('missing'))
    return set()


def record_reconcile(live_session_id, missing, *, module_catalogue_id='', source='', correlation_id=''):
    """Note what a save found: one summary event, plus one per newly missing session."""
    previous = set()
    previous_starts = {}
    for event in reversed(read_events([live_session_id], limit=200)):
        if event.get('event_type') == EVENT_RECONCILED:
            for item in (event.get('detail') or {}).get('missing') or []:
                previous.add(int(item.get('sessionNumber') or 0))
                previous_starts[int(item.get('sessionNumber') or 0)] = minute_key(item.get('startDateTimeUtc'))
            break
    record_event(live_session_id, EVENT_RECONCILED, module_catalogue_id=module_catalogue_id,
                 correlation_id=correlation_id, trigger=source,
                 detail={'missing': list(missing or []), 'source': source},
                 outcome='attention' if missing else 'success')
    for item in missing or []:
        number = int(item.get('sessionNumber') or 0)
        if number in previous and previous_starts.get(number) == minute_key(item.get('startDateTimeUtc')):
            continue
        record_event(live_session_id, EVENT_MISSING, session_number=number, module_catalogue_id=module_catalogue_id,
                     correlation_id=correlation_id, trigger=source, outcome='attention', detail=item)
