"""Read Eventbrite occurrences and ticket holders. Never infer attendance from orders."""
import os
import re
import time
from dataclasses import dataclass

import requests
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from .models import HubEventbriteEvent, HubEventbriteRegistration


class ImportFailure(Exception):
    """Only safe, aggregate diagnostics may leave the import."""


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9]{1,64}', value):
        raise ImportFailure('Invalid Eventbrite identifier.')
    return value


def instant(value):
    parsed = parse_datetime(value)
    if not parsed or timezone.is_naive(parsed):
        raise ImportFailure('Missing Eventbrite UTC timestamp.')
    return parsed


def optional_flag(row, key):
    value = row.get(key)
    if value is not None and type(value) is not bool:
        raise ImportFailure('Invalid Eventbrite attendance or cancellation flag.')
    return value


class EventbriteReader:
    def __init__(self, client):
        if settings.INTEGRATIONS_TEST_MODE:
            raise ImportFailure('External Eventbrite reads are disabled in test mode.')
        self.organization = identifier(os.environ.get('EVENTBRITE_ORGANIZATION_ID', '').strip())
        self.client = client
        token = os.environ.get('EVENTBRITE_PRIVATE_TOKEN', '').strip()
        if not token:
            raise ImportFailure('Missing Eventbrite private token.')
        self.client.headers.update({'Authorization': 'Bearer ' + token})

    def _page(self, path, key, params):
        for attempt in range(3):
            try:
                response = self.client.get('https://www.eventbriteapi.com/v3/' + path,
                                           params=params.copy(), timeout=(12, 45), allow_redirects=False)
                if response.status_code != 200:
                    raise ImportFailure(f'Eventbrite {key} returned HTTP {response.status_code}.')
                return response.json()
            except (requests.Timeout, requests.ConnectionError):
                if attempt == 2:
                    raise ImportFailure(f'Eventbrite {key} connection failed after three attempts.') from None
                time.sleep(2 ** attempt)
            except (requests.RequestException, ValueError):
                raise ImportFailure(f'Eventbrite {key} request failed.') from None

    def records(self, path, key, **params):
        seen, cursors = set(), set()
        total = None
        while True:
            data = self._page(path, key, params)
            page = data['pagination']
            if not isinstance(data[key], list) or type(page.get('has_more_items')) is not bool:
                raise ImportFailure('Invalid Eventbrite page.')
            if total is None:
                total = page.get('object_count')
            for item in data[key]:
                pk = identifier(item['id'])
                if pk in seen:
                    raise ImportFailure('Duplicate Eventbrite record. Retry the full import.')
                seen.add(pk)
                yield item
            if not page['has_more_items']:
                if total is not None and len(seen) != total:
                    raise ImportFailure('Incomplete Eventbrite result count.')
                return
            cursor = page.get('continuation')
            if not cursor or cursor in cursors or not data[key]:
                raise ImportFailure('Invalid Eventbrite continuation.')
            cursors.add(cursor)
            params['continuation'] = cursor

    def events(self):
        return self.records(f'organizations/{self.organization}/events/', 'events',
                            time_filter='all', show_series_parent='false', page_size=30)

    def attendees(self, event_id):
        return self.records(f'events/{identifier(event_id)}/attendees/', 'attendees')


@dataclass
class Snapshot:
    event: HubEventbriteEvent
    tickets: list[HubEventbriteRegistration]


def collect(reader, scope):
    if scope not in ('all', 'online', 'in-person'):
        raise ImportFailure('Choose an explicit Eventbrite scope.')
    started = timezone.now()
    snapshots = []
    try:
        events = list(reader.events())
        for raw in events:
            if raw['organization_id'] != reader.organization:
                raise ImportFailure('Eventbrite organization mismatch.')
            if raw.get('is_series_parent'):
                continue
            if scope != 'all' and raw['online_event'] is not (scope == 'online'):
                continue
            event = HubEventbriteEvent(
                event_id=identifier(raw['id']), organization_id=reader.organization,
                title=raw['name']['text'].strip(), status=raw['status'].strip(),
                starts_at=instant(raw['start']['utc']), ends_at=instant(raw['end']['utc']),
                synced_at=started,
            )
            if not event.title or not event.status or event.ends_at < event.starts_at:
                raise ImportFailure('Incomplete Eventbrite event.')
            tickets = []
            for row in reader.attendees(event.pk):
                if row['event_id'] != event.pk:
                    raise ImportFailure('Eventbrite ticket belongs to another event.')
                profile = row.get('profile') or {}
                tickets.append(HubEventbriteRegistration(
                    event_id=event.pk, attendee_id=identifier(row['id']),
                    name=(profile.get('name') or '').strip(), email=(profile.get('email') or '').strip().lower(),
                    status=(row.get('status') or '').strip(), checked_in=optional_flag(row, 'checked_in'),
                    cancelled=optional_flag(row, 'cancelled'), refunded=optional_flag(row, 'refunded'),
                    last_seen_at=started,
                ))
            snapshots.append(Snapshot(event, tickets))
    except (TypeError, ValueError, KeyError, AttributeError):
        raise ImportFailure('Malformed Eventbrite response. No records imported.') from None
    if not snapshots:
        raise ImportFailure('No Eventbrite events in the selected scope.')
    return snapshots


@transaction.atomic
def persist(snapshots):
    """Publish a complete batch. Preserve absent tickets with their previous last_seen_at."""
    for snapshot in sorted(snapshots, key=lambda s: s.event.pk):
        event = snapshot.event
        current, created = HubEventbriteEvent.objects.select_for_update().get_or_create(
            event_id=event.pk, defaults={field: getattr(event, field) for field in
                                        ('organization_id', 'title', 'status', 'starts_at', 'ends_at', 'synced_at')})
        if not created:
            if current.organization_id != event.organization_id or current.synced_at > event.synced_at:
                raise ImportFailure('Conflicting or newer Eventbrite snapshot. No changes saved.')
            event.save(force_update=True)
        HubEventbriteRegistration.objects.bulk_create(
            snapshot.tickets, batch_size=250, update_conflicts=True, unique_fields=['event', 'attendee_id'],
            update_fields=['name', 'email', 'status', 'checked_in', 'cancelled', 'refunded', 'last_seen_at'])
