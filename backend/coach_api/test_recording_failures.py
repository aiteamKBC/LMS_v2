"""Privacy-safe discovery failure boundaries and bounded retries."""
from datetime import datetime, timezone
from io import BytesIO
import json
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlencode

from django.test import SimpleTestCase

from .graph_transport import GraphRequestError
from .recordings_errors import (CalendarOccurrenceChanged, ExternalMeetingTenant,
                                TeamsMeetingUnavailable, evidence_failure)
from .recordings_calendar_sync import graph_target


class RecordingFailureTests(SimpleTestCase):
    def test_transport_status_survives_without_a_nested_http_error(self):
        for status, code, retryable in ((403, 'evidence_access_denied', False),
                                        (404, 'evidence_meeting_unresolved', False),
                                        (429, 'evidence_throttled', True),
                                        (503, 'evidence_unavailable', True)):
            with self.subTest(status=status):
                failure = GraphRequestError('private diagnostic', status=status)
                self.assertEqual(evidence_failure(failure), {'code': code, 'retryable': retryable})

    def test_permanent_boundaries_are_distinct_from_temporary_failures(self):
        for error, code in ((CalendarOccurrenceChanged(), 'evidence_occurrence_changed'),
                            (ExternalMeetingTenant(), 'evidence_external_tenant'),
                            (TeamsMeetingUnavailable(), 'evidence_meeting_unresolved'),
                            (PermissionError(), 'access_revoked')):
            self.assertEqual(evidence_failure(error), {'code':code, 'retryable':False})
        self.assertEqual(evidence_failure(TimeoutError()), {'code':'evidence_timeout', 'retryable':True})
        for status, code, retryable in ((404,'evidence_meeting_unresolved',False),
                                        (403,'evidence_access_denied',False),
                                        (429,'evidence_throttled',True),
                                        (503,'evidence_unavailable',True)):
            wrapped = RuntimeError('Private upstream body must not be persisted')
            wrapped.__cause__ = HTTPError('https://graph.microsoft.com/private', status, 'failure', {}, BytesIO())
            self.assertEqual(evidence_failure(wrapped), {'code':code,'retryable':retryable})

    def test_foreign_tenant_never_triggers_an_unauthorised_lookup(self):
        tenant='11111111-1111-4111-8111-111111111111'
        link='https://teams.microsoft.com/l/meetup-join/19%3ameeting_test%40thread.v2/0?'+urlencode({'context':json.dumps({'Tid':'22222222-2222-4222-8222-222222222222'})})
        event={'onlineMeeting':{'joinUrl':link},'organizer':{'emailAddress':{'address':'external@example.invalid'}}}
        with patch('coach_api.views.get_graph_settings',return_value={'tenant_id':tenant}), \
                patch('coach_api.views.microsoft_graph_request') as get:
            with self.assertRaises(ExternalMeetingTenant):
                graph_target({'owner':'coach@example.invalid'}, event)
        get.assert_not_called()

    def test_missing_organizer_rechecks_only_the_original_occurrence_and_never_guesses_ownership(self):
        context = {'owner': 'coach@example.invalid', 'event': 'one',
                   'start': '2026-11-26T12:00:00+00:00', 'end': '2026-11-26T13:00:00+00:00'}
        event = {'id': 'one', 'onlineMeeting': {'joinUrl': 'https://teams.microsoft.com/meet/session'},
                 'start': {'dateTime': context['start']}, 'end': {'dateTime': context['end']}}
        with patch('coach_api.views.get_graph_settings', return_value={'tenant_id': 'tenant'}), \
                patch('coach_api.views.microsoft_graph_request', return_value=event) as request:
            with self.assertRaises(TeamsMeetingUnavailable) as caught:
                graph_target(context, event)
            self.assertFalse(evidence_failure(caught.exception)['retryable'])
            request.assert_called_once()
            self.assertIn('/events/one?', request.call_args.args[1])
            request.return_value = {**event, 'onlineMeeting': {'joinUrl': 'https://teams.microsoft.com/meet/replaced'},
                                    'organizer': {'emailAddress': {'address': context['owner']}}}
            with self.assertRaises(CalendarOccurrenceChanged):
                graph_target(context, event)
            self.assertEqual(request.call_count, 2)

    def test_rescheduled_entry_cannot_attach_the_new_occurrence_recording(self):
        context={'owner':'coach@example.invalid','event':'one','start':'2026-11-26T12:00:00+00:00','end':'2026-11-26T13:00:00+00:00'}
        current={'id':'one','start':{'dateTime':'2026-11-27T12:00:00Z'},'end':{'dateTime':'2026-11-27T13:00:00Z'}}
        with patch('coach_api.views.microsoft_graph_request',return_value=current) as get:
            with self.assertRaises(CalendarOccurrenceChanged):
                graph_target(context,{})
        self.assertEqual(get.call_count,1)
