"""Instant delivery against a pretend AppSync. Nothing here reaches AWS.

Needs PostgreSQL: python -m messaging.run_postgres_tests messaging.test_realtime
"""
import json
import os
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from unittest.mock import Mock, patch

from django.conf import settings
from django.db import DatabaseError
from django.test import override_settings
from django.utils import timezone

from login.models import LoginSession
from login.sessions import issue_session, revoke_session

from . import realtime
from . import test_messaging as chat
from .apps import realtime_settings
from .deploy import authorizer
from .models import Message

HOST, SECRET = 'abc123.appsync-api.eu-west-2.amazonaws.com', 'synthetic-secret-' * 3


def ask(token, operation='EVENT_SUBSCRIBE', channel=None):
    with patch.dict(os.environ, MESSAGING_REALTIME_SECRET=SECRET):
        answer = authorizer.handler({'authorizationToken': token, 'requestContext': {
            'operation': operation, 'channel': channel}}, None)
    assert answer['ttlOverride'] == 0
    return answer['isAuthorized']


@unittest.skipUnless(getattr(settings, 'MESSAGING_TEST_ISOLATED', False), 'Run messaging.run_postgres_tests')
class RealtimeTests(chat.People):
    def setUp(self):
        super().setUp()
        self.enterContext(override_settings(MESSAGING_APPSYNC_HOST=HOST, MESSAGING_REALTIME_SECRET=SECRET))
        self.pool = ThreadPoolExecutor(4)
        self.addCleanup(self.pool.shutdown)
        self.enterContext(patch.object(realtime, '_pool', self.pool))
        self.sent = []
        self.appsync = self.enterContext(patch.object(realtime, '_post', side_effect=self.accept))
        self.group('G1', 'Group A')
        self.group('G2', 'Group B')
        self.tutor = self.coach(900)
        self.a, self.b, self.c = self.learner(1, 'G1'), self.learner(2, 'G1'), self.learner(3, 'G2')

    def accept(self, body):
        self.sent.append(json.loads(body))
        return 200

    def delivered(self):
        """Everything published so far, by channel."""
        self.pool.shutdown()
        self.pool = realtime._pool = ThreadPoolExecutor(4)
        self.addCleanup(self.pool.shutdown)
        sent, self.sent = self.sent, []
        return {'/' + item['channel']: json.loads(item['events'][0]) for item in sent}

    def connect(self, account):
        response = self.get(account, 'realtime/')
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def test_message_reaches_each_member_once_saved(self):
        thread = self.open(self.a, kind='group')
        details = {name: self.connect(account) for name, account in
                   (('a', self.a), ('b', self.b), ('coach', self.tutor), ('outsider', self.c))}
        self.assertEqual(details['b']['url'], 'wss://abc123.appsync-realtime-api.eu-west-2.amazonaws.com/event/realtime')
        saved = self.say(self.a, thread, 'سلام').json()
        sent = self.delivered()
        self.assertEqual(set(sent), {details[name]['channel'] for name in ('a', 'b', 'coach')})
        self.assertEqual(sent[details['b']['channel']], {
            'type': 'message', 'threadId': thread, 'previousId': None, 'message': {**saved, 'isMine': False, 'clientId': None}})
        self.assertTrue(sent[details['a']['channel']]['message']['isMine'])
        self.say(self.b, thread, 'Next')
        self.assertEqual(self.delivered()[details['a']['channel']]['previousId'], saved['id'])

    def test_deletion_reaches_everyone_once(self):
        thread = self.open(self.a, kind='group')
        channels = {self.connect(account)['channel'] for account in (self.a, self.b, self.tutor)}
        self.connect(self.c)
        message = self.say(self.a, thread, 'Hello').json()['id']
        self.delivered()
        self.delete(self.a, message)
        self.assertEqual(self.delivered(), dict.fromkeys(channels, {'type': 'deleted', 'threadId': thread, 'messageId': message}))
        self.delete(self.a, message)
        self.assertEqual(self.delivered(), {})

    def test_a_reaction_reaches_everyone_from_their_own_side(self):
        thread = self.open(self.a, kind='group')
        channels = {name: self.connect(account)['channel'] for name, account in (('a', self.a), ('b', self.b), ('coach', self.tutor))}
        self.connect(self.c)
        message = self.say(self.a, thread, 'Hello').json()['id']
        self.delivered()
        for _ in range(2):  # the second changes nothing
            self.post(self.b, f'messages/{message}/reaction/', {'emoji': '👍'})
        event = lambda mine: {'type': 'reaction', 'threadId': thread, 'messageId': message, 'reactionsVersion': 1,
                              'reactions': [{'emoji': '👍', 'count': 1, 'mine': mine, 'names': [] if mine else ['Learner 2']}]}
        self.assertEqual(self.delivered(), {channels['a']: event(False), channels['b']: event(True), channels['coach']: event(False)})

    def test_read_is_announced_once_everyone_has_read(self):
        thread = self.open(self.a, kind='group')
        channels = {name: self.connect(account)['channel'] for name, account in
                    (('a', self.a), ('b', self.b), ('coach', self.tutor), ('outsider', self.c))}
        message = self.say(self.a, thread, 'Hello').json()['id']
        self.delivered()
        self.read(self.b, thread, message)
        self.assertEqual(self.delivered(), {})  # not everyone yet
        self.read(self.tutor, thread, message)
        # Only the sender hears about it.
        self.assertEqual(self.delivered(), {channels['a']: {'type': 'read', 'threadId': thread, 'seenThrough': message}})
        self.read(self.tutor, thread, message)
        self.assertEqual(self.delivered(), {})

    def test_private_message_reaches_only_its_two_people(self):
        thread = self.open(self.a, kind='peer', recipientId='2')
        self.say(self.a, thread)
        self.assertEqual(set(self.delivered()), {self.connect(self.a)['channel'], self.connect(self.b)['channel']})

    def test_delivery_stops_at_sign_out_move_and_idle(self):
        thread = self.open(self.a, kind='group')
        channel = self.connect(self.b)['channel']
        _, phone, _ = issue_session(self.b)
        phone = '/' + realtime.channel_for(phone.pk)
        self.say(self.a, thread)
        self.assertLessEqual({channel, phone}, set(self.delivered()))
        revoke_session(self.sessions[self.b.pk])  # one device; the other goes on
        self.say(self.a, thread)
        sent = self.delivered()
        self.assertNotIn(channel, sent)
        self.assertIn(phone, sent)
        LoginSession.objects.filter(account_id=self.b.pk).update(last_seen_at=timezone.now() - timedelta(minutes=21))
        self.say(self.a, thread)
        self.assertNotIn(phone, self.delivered())
        LoginSession.objects.filter(account_id=self.b.pk).update(last_seen_at=timezone.now())
        chat.move(2, group_id='G2')
        self.say(self.a, thread)
        self.assertNotIn(phone, self.delivered())

    def test_refused_and_repeated_sends_publish_nothing(self):
        thread, reference = self.open(self.a, kind='group'), '6f9c2f0e-0f8b-4d0c-9d55-0b7f3f0b8a11'
        self.assertEqual(self.say(self.c, thread).status_code, 403)
        self.assertEqual(self.say(self.a, thread, ' ').status_code, 400)
        self.assertEqual(self.delivered(), {})
        self.say(self.a, thread, 'Once', reference)
        self.assertTrue(self.delivered())
        self.assertEqual(self.say(self.a, thread, 'Once', reference).status_code, 200)
        self.assertEqual(self.delivered(), {})

    def test_a_delivery_failure_never_loses_or_fails_a_message(self):
        thread = self.open(self.a, kind='peer', recipientId='2')
        for effect, calls in ((OSError('down'), 4), (RuntimeError('no credentials'), 2), ([500, 200, 200, 200], 3), ([403] * 2, 2)):
            self.appsync.reset_mock()
            self.appsync.side_effect = effect
            self.assertEqual(self.say(self.a, thread).status_code, 201)
            self.delivered()
            self.assertEqual(self.appsync.call_count, calls, effect)
        with patch.object(realtime.LoginSession.objects, 'filter', side_effect=DatabaseError('down')):
            self.assertEqual(self.say(self.a, thread).status_code, 201)
        self.assertEqual(Message.objects.count(), 5)
        self.assertEqual(realtime._waiting._value, realtime.MAX_WAITING)

    def test_token_opens_only_its_own_channel(self):
        mine, other = self.connect(self.a), self.connect(self.b)
        token = mine['token']
        self.assertTrue(ask(token, 'EVENT_CONNECT'))
        self.assertTrue(ask(token, channel=mine['channel']))
        for channel in (other['channel'], '/messaging/*', '/*', '', None):
            self.assertFalse(ask(token, channel=channel), channel)
        self.assertFalse(ask(token, 'EVENT_PUBLISH', mine['channel']))
        claims, signature = token.split('.')
        for bad in ('', '.', 'x', claims, f'{claims}.', f'{claims}.é', f'{other["token"].split(".")[0]}.{signature}', None):
            self.assertFalse(ask(bad, 'EVENT_CONNECT'), bad)
        name = mine['channel'].strip('/')
        self.assertFalse(ask(realtime.token_for(name, int(time.time()) - 1), 'EVENT_CONNECT'))
        self.assertLessEqual(mine['expiresAt'] - time.time(), 900)

    def test_signed_out_people_get_no_token(self):
        revoke_session(self.sessions[self.a.pk])
        self.assertEqual(self.get(self.a, 'realtime/').status_code, 401)

    def test_off_until_fully_configured(self):
        thread = self.open(self.a, kind='group')
        for host, secret, errors in (('', '', 0), (HOST, '', 1), ('', SECRET, 1), (HOST, 'short', 1), ('evil.example', SECRET, 1)):
            with override_settings(MESSAGING_APPSYNC_HOST=host, MESSAGING_REALTIME_SECRET=secret):
                self.assertEqual(len(realtime_settings(None)), errors, (host, bool(secret)))
                self.assertEqual(self.connect(self.a), {'enabled': False})
                self.assertEqual(self.say(self.a, thread).status_code, 201)
        self.assertEqual((realtime_settings(None), self.delivered()), ([], {}))


class PublishRequestTests(unittest.TestCase):
    @override_settings(MESSAGING_APPSYNC_HOST=HOST, MESSAGING_REALTIME_SECRET=SECRET)
    def test_request_is_signed_for_appsync(self):
        from botocore.credentials import Credentials
        session = Mock()
        session.get_credentials.return_value = Credentials('AKIASYNTHETIC', 'synthetic', 'session-token')
        with patch.object(realtime, '_aws', return_value=session), \
                patch('requests.post', return_value=Mock(status_code=200)) as post:
            self.assertEqual(realtime._post('{"channel": "messaging/x"}'), 200)
        self.assertEqual(post.call_args.args, (f'https://{HOST}/event',))
        sent = post.call_args.kwargs
        self.assertEqual(sent['data'], b'{"channel": "messaging/x"}')
        self.assertIn('/eu-west-2/appsync/aws4_request', sent['headers']['Authorization'])
        self.assertEqual(sent['headers']['X-Amz-Security-Token'], 'session-token')
