import os
from io import StringIO
from unittest.mock import Mock, patch

import requests
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from .hub_eventbrite import EventbriteReader, ImportFailure, collect, persist
from .models import HubEventbriteEvent, HubEventbriteRegistration


def event(pk='1', online=True):
    return dict(id=pk, organization_id='5', online_event=online, name={'text': 'Workshop'},
                start={'utc': '2026-09-01T09:00:00Z'}, end={'utc': '2026-09-01T10:00:00Z'},
                status='completed')


def ticket(pk='9', **kwargs):
    return dict(id=pk, event_id='1', profile={'name': 'Example', 'email': ' Example@invalid.test '}, **kwargs)


def page(key, rows, cursor=None, count=None):
    response = Mock(status_code=200)
    response.json.return_value = {key: rows, 'pagination': dict(
        has_more_items=bool(cursor), continuation=cursor, object_count=count)}
    return response


@override_settings(INTEGRATIONS_TEST_MODE=False)
@patch.dict(os.environ, EVENTBRITE_PRIVATE_TOKEN='test-only', EVENTBRITE_ORGANIZATION_ID='5')
class EventbriteTests(TestCase):
    def setUp(self):
        self.client_mock = Mock(headers={})
        session = self.enterContext(patch('qms_api.management.commands.quality_eventbrite.requests.Session'))
        session.return_value.__enter__.return_value = self.client_mock

    def run_import(self, responses, apply=True, scope='all'):
        self.client_mock.get.side_effect = responses
        out = StringIO()
        call_command('quality_eventbrite', scope=scope, apply=apply, stdout=out)
        return out.getvalue()

    def test_preview_skips_out_of_scope_events_and_writes_nothing(self):
        out = self.run_import([page('events', [event(), event('2', False)]),
                               page('attendees', [ticket()])], False, 'online')
        self.assertIn('Preview events=1 tickets=1', out)
        self.assertNotIn('@', out)
        self.assertFalse(HubEventbriteEvent.objects.exists())
        self.assertEqual(self.client_mock.get.call_count, 2)

    @patch('qms_api.hub_eventbrite.time.sleep')
    def test_timeout_retries_only_the_failed_read(self, sleep):
        self.run_import([page('events', [event()]), requests.Timeout(), page('attendees', [ticket()])])
        sleep.assert_called_once_with(1)
        self.assertEqual(self.client_mock.get.call_args_list[1], self.client_mock.get.call_args_list[2])
        self.assertEqual(HubEventbriteRegistration.objects.count(), 1)

    def test_pages_empty_events_flags_and_repeat_import(self):
        self.run_import([page('events', [event()], 'next', 2), page('events', [event('2')], count=2),
                         page('attendees', [ticket(checked_in=False)], 'more', 2),
                         page('attendees', [ticket('10', checked_in=True)], count=2),
                         page('attendees', [])])
        self.assertEqual(self.client_mock.get.call_args_list[3].kwargs['params']['continuation'], 'more')
        self.assertTrue(all(not c.kwargs['allow_redirects'] for c in self.client_mock.get.call_args_list))
        self.assertEqual(HubEventbriteEvent.objects.count(), 2)
        self.assertEqual(HubEventbriteRegistration.objects.count(), 2)
        self.run_import([page('events', [event()]), page('attendees', [ticket(cancelled=True, refunded=True)])])
        updated = HubEventbriteRegistration.objects.get(attendee_id='9')
        self.assertEqual(updated.email, 'example@invalid.test')
        self.assertTrue(updated.cancelled and updated.refunded)
        self.assertIsNone(updated.checked_in)
        self.assertEqual(updated.last_seen_at, updated.event.synced_at)
        self.assertEqual(HubEventbriteRegistration.objects.count(), 2)
        self.assertLess(HubEventbriteRegistration.objects.get(attendee_id='10').last_seen_at, updated.event.synced_at)

    def test_invalid_or_partial_data_does_not_publish(self):
        for responses in (
            [page('events', [dict(event(), organization_id='7')])],
            [page('events', [event()]), page('attendees', [dict(ticket(), event_id='8')])],
            [page('events', [event()]), page('attendees', [ticket(checked_in='false')])],
            [page('events', [event()]), page('attendees', [ticket()], count=2)],
            [page('events', [event()]), page('attendees', [ticket(), ticket()])],
            [page('events', [event(), event('2')]), page('attendees', [ticket()]), Mock(status_code=403)],
            [page('events', [event()], 'same'), page('events', [event('2')], 'same')],
        ):
            with self.assertRaises(CommandError):
                self.run_import(responses)
            self.assertFalse(HubEventbriteEvent.objects.exists())

    def test_stale_batch_cannot_overwrite_or_partially_commit(self):
        reader = EventbriteReader(self.client_mock)
        self.client_mock.get.side_effect = [page('events', [event(), event('2')]),
                                            page('attendees', [ticket()]), page('attendees', [])]
        stale = collect(reader, 'all')
        self.run_import([page('events', [event('2')]), page('attendees', [])])
        with self.assertRaises(ImportFailure):
            persist(stale)
        self.assertEqual(list(HubEventbriteEvent.objects.values_list('pk', flat=True)), ['2'])
        self.assertFalse(HubEventbriteRegistration.objects.exists())
