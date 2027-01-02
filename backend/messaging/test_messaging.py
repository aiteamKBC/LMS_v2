"""API tests through the real URLs, middleware and login sessions. Synthetic people only.

Needs PostgreSQL: python -m messaging.run_postgres_tests
"""
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest.mock import patch

from django.conf import settings
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection, connections
from django.test import Client, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from learner_api.models import EnrolmentUser, LearnerProfile, StaffUser
from login.models import LoginAccount
from login.sessions import COOKIE_NAME, issue_session, revoke_session

from . import images
from .apps import one_chat_only
from .models import Message, ReadCursor, Thread

BASE = '/learner_api/messaging/'


class People(unittest.TestCase):
    """Synthetic learners, coaches and groups, plus signed-in API calls.

    Everything is committed: requests use two database aliases and close their
    connections, so a test transaction would hide data from the code under test.
    """

    def setUp(self):
        self.enterContext(override_settings(MESSAGING_ENABLED=True, MESSAGING_TESTERS={'*'}, KBC_MOBILE_COMMS_ENABLED=False))
        self.addCleanup(self.clear)
        cache.clear()
        self.clients, self.sessions = {}, {}
        self.files = {}  # instead of the LMS file storage
        for name, replacement in (('_save', self.files.__setitem__), ('_load', self.files.__getitem__), ('_remove', self.files.pop)):
            self.enterContext(patch.object(images, name, replacement))
        self.enterContext(patch.object(images.evidence_storage, 'azure_configured', return_value=True))

    def clear(self):
        with connection.cursor() as cursor:
            cursor.execute('''TRUNCATE messaging.threads, messaging.messages, messaging.read_cursors, messaging.blocks,
                messaging.reports, messaging.photos, messaging.attachments, messaging.reactions, curriculum.groups,
                login."Login_accounts", login."Login_sessions", enrolment."Created_users", enrolment."Staff_users",
                "Learner".learners''')
        cache.clear()

    def group(self, group_id, name):
        with connection.cursor() as cursor:
            cursor.execute('INSERT INTO curriculum.groups VALUES (%s, %s)', [group_id, name])

    def coach(self, number, email=None, access='coach'):
        email = email or f'coach{number}@example.test'
        StaffUser.objects.create(id=number, email=email, access=access)
        return self.sign_in(LoginAccount.objects.create(
            subject_type='staff', subject_id=number, role='staff', email=f'login{number}@example.test',
            display_name=f'Coach {number}'))

    def learner(self, number, group_id, coach='coach900@example.test', cohort='C1', kind='apprenticeship', label=''):
        EnrolmentUser.all_learners.create(id=number, learner_type=kind, email=f'learner{number}@example.test')
        LearnerProfile.objects.create(
            # Deliberately not the enrolment id: the two sequences are independent.
            id=number + 50_000, enrolment_id=number, lifecycle_status='active', full_name=f'Learner {number}',
            email=f'learner{number}@example.test', learner_type=kind, cohort_id=cohort, group_id=group_id,
            group_name=label, coach_email=coach)
        return self.sign_in(LoginAccount.objects.create(
            subject_type='learner', subject_id=number, role='learner', email=f'learner{number}@example.test'))

    def sign_in(self, account):
        token, session, _ = issue_session(account)
        client = Client()
        client.cookies[COOKIE_NAME] = token
        self.clients[account.pk], self.sessions[account.pk] = client, session
        return account

    def get(self, account, path):
        return self.clients[account.pk].get(BASE + path)

    def post(self, account, path, data, **headers):
        return self.clients[account.pk].post(BASE + path, data, content_type='application/json',
                                             headers={'X-Requested-With': 'XMLHttpRequest', **headers})

    def open(self, account, **data):
        response = self.post(account, 'threads/', data)
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()['id']

    def say(self, account, thread, text='Hello', client_id=None, **extra):
        return self.post(account, f'threads/{thread}/messages/', {'body': text, 'clientId': client_id or str(uuid.uuid4()), **extra})

    def send_images(self, account, thread, *contents, client_id=None, **data):
        return self.clients[account.pk].post(f'{BASE}threads/{thread}/messages/', {
            'clientId': client_id or str(uuid.uuid4()), **data,
            'images': [SimpleUploadedFile('photo.jpg', content) for content in contents]},
            headers={'X-Requested-With': 'XMLHttpRequest'})

    def send_voice(self, account, thread, content, client_id=None, **data):
        return self.clients[account.pk].post(f'{BASE}threads/{thread}/messages/', {
            'clientId': client_id or str(uuid.uuid4()), **data, 'voice': SimpleUploadedFile('voice.webm', content)},
            headers={'X-Requested-With': 'XMLHttpRequest'})

    def read(self, account, thread, message):
        response = self.post(account, f'threads/{thread}/read/', {'messageId': message})
        self.assertEqual(response.status_code, 200, response.content)

    def delete(self, account, message):
        return self.clients[account.pk].delete(f'{BASE}messages/{message}/', headers={'X-Requested-With': 'XMLHttpRequest'})

    def listed(self, account):
        response = self.get(account, 'threads/')
        self.assertEqual(response.status_code, 200, response.content)
        return {item['id']: item for item in response.json()['threads']}


def move(number, **values):
    LearnerProfile.objects.filter(enrolment_id=number).update(**values)


@unittest.skipUnless(getattr(settings, 'MESSAGING_TEST_ISOLATED', False), 'Run messaging.run_postgres_tests')
class MessagingTests(People):
    def setUp(self):
        super().setUp()
        self.group('G1', 'Group A')
        self.group('G2', 'Group A')  # the same name in another cohort
        self.group('G3', 'Group C')
        self.coach1, self.coach2 = self.coach(900), self.coach(901)
        self.a = self.learner(1, 'G1')
        self.b = self.learner(2, 'G1', kind='commercial')
        self.c = self.learner(3, 'G2', coach='coach901@example.test', cohort='C2')
        self.d = self.learner(4, 'G3', coach='coach901@example.test')  # same cohort as a and b

    def refused(self, account, thread):
        self.assertNotIn(thread, self.listed(account))
        self.assertEqual(self.get(account, f'threads/{thread}/messages/').status_code, 403)
        before = Message.objects.count()
        self.assertEqual(self.say(account, thread).status_code, 403)
        self.assertEqual(self.post(account, f'threads/{thread}/read/', {'messageId': 1}).status_code, 403)
        self.assertEqual(Message.objects.count(), before)

    def test_session_and_directory(self):
        self.assertEqual(self.get(self.a, 'session/').json(), {
            'accountId': str(self.a.pk), 'role': 'learner', 'name': 'Learner 1',
            'cohortId': 'C1', 'groupId': 'G1', 'groupName': 'Group A'})
        self.assertEqual(self.get(self.a, 'directory/').json(), {
            'me': {'name': 'Learner 1', 'photo': None}, 'people': [{'id': '2', 'name': 'Learner 2', 'photo': None}], 'coach': {'id': '900', 'name': 'Coach 900', 'photo': None},
            'groups': [{'id': 'G1', 'name': 'Group A', 'memberCount': 3, 'photo': None}]})
        self.assertEqual(self.get(self.coach2, 'directory/').json(), {
            'me': {'name': 'Coach 901', 'photo': None}, 'people': [{'id': '3', 'name': 'Learner 3', 'photo': None}, {'id': '4', 'name': 'Learner 4', 'photo': None}], 'coach': None,
            'groups': [{'id': 'G2', 'name': 'Group A', 'memberCount': 2, 'photo': None}, {'id': 'G3', 'name': 'Group C', 'memberCount': 2, 'photo': None}]})

    def test_group_members_are_shown_to_members_only(self):
        members = [{'id': '900', 'name': 'Coach 900', 'role': 'coach', 'isMe': False, 'photo': None},
                   {'id': '1', 'name': 'Learner 1', 'role': 'learner', 'isMe': True, 'photo': None},
                   {'id': '2', 'name': 'Learner 2', 'role': 'learner', 'isMe': False, 'photo': None}]
        self.assertEqual(self.get(self.a, 'members/').json(), {'members': members})
        self.assertEqual([row['name'] for row in self.get(self.coach1, 'members/?groupId=G1').json()['members']],
                         ['Coach 900', 'Learner 1', 'Learner 2'])
        for outsider in (self.c, self.d, self.coach2):
            self.assertEqual(self.get(outsider, 'members/?groupId=G1').status_code, 403)
        self.assertEqual(self.get(self.coach1, 'members/').status_code, 400)

    def test_group_chat_reaches_members_only(self):
        thread = self.open(self.a, kind='group')
        self.assertEqual(self.open(self.coach1, kind='group', groupId='G1'), thread)
        self.assertEqual(self.say(self.a, thread, '  Hello group ').status_code, 201)
        item = self.listed(self.b)[thread]
        self.assertEqual((item['kind'], item['name'], item['groupId'], item['unread']), ('group', 'Group A', 'G1', 1))
        self.assertEqual({key: item['lastMessage'][key] for key in ('body', 'sender', 'isMine')},
                         {'body': 'Hello group', 'sender': 'Learner 1', 'isMine': False})
        self.assertEqual(self.listed(self.a)[thread]['unread'], 0)
        self.say(self.coach1, thread, 'Hi all')
        roles = [(row['senderRole'], row['isMine']) for row in self.get(self.b, f'threads/{thread}/messages/').json()['messages']]
        self.assertEqual(roles, [('learner', False), ('coach', False)])
        for outsider in (self.c, self.d, self.coach2):
            self.refused(outsider, thread)

    def test_groups_with_one_name_and_groups_in_one_cohort_stay_separate(self):
        first, second = self.open(self.a, kind='group'), self.open(self.c, kind='group')
        self.assertNotEqual(first, second)
        self.assertEqual(self.post(self.a, 'threads/', {'kind': 'group', 'groupId': 'G2'}).status_code, 403)
        for outsider in ('3', '4'):  # same group name; same cohort
            self.assertEqual(self.post(self.a, 'threads/', {'kind': 'peer', 'recipientId': outsider}).status_code, 403)

    def test_peer_chat_is_private_to_two_classmates(self):
        e = self.learner(5, 'G1')
        thread = self.open(self.a, kind='peer', recipientId='2')
        self.assertEqual(self.open(self.b, kind='peer', recipientId='1'), thread)
        self.assertEqual(self.say(self.a, thread).status_code, 201)
        self.assertEqual(self.listed(self.b)[thread]['name'], 'Learner 1')
        for outsider in (e, self.coach1, self.c):
            self.refused(outsider, thread)
        self.assertEqual(self.post(self.a, 'threads/', {'kind': 'peer', 'recipientId': '1'}).status_code, 403)
        self.assertEqual(self.post(self.coach1, 'threads/', {'kind': 'peer', 'recipientId': '1'}).status_code, 403)

    def test_coach_chat(self):
        thread = self.open(self.a, kind='coach')
        self.assertEqual(self.open(self.coach1, kind='coach', recipientId='1'), thread)
        self.assertEqual(self.say(self.coach1, thread).status_code, 201)
        self.assertEqual(self.listed(self.a)[thread]['name'], 'Coach 900')
        # The coach's page matches a conversation to a learner by id, not by name.
        self.assertEqual(self.listed(self.coach1)[thread]['recipientId'], '1')
        self.assertNotIn('recipientId', self.listed(self.a)[thread])
        self.assertEqual(self.post(self.coach2, 'threads/', {'kind': 'coach', 'recipientId': '1'}).status_code, 403)
        for outsider in (self.b, self.coach2):
            self.refused(outsider, thread)
        # A new coach ends the old conversation for both sides and starts a separate one.
        move(1, coach_email='coach901@example.test')
        self.refused(self.a, thread)
        self.refused(self.coach1, thread)
        self.assertNotEqual(self.open(self.a, kind='coach'), thread)

    def test_confirmed_move_changes_access_at_once(self):
        group, peer = self.open(self.a, kind='group'), self.open(self.a, kind='peer', recipientId='2')
        coach = self.open(self.a, kind='coach')
        move(1, group_id='G3')
        self.refused(self.a, group)
        self.refused(self.a, peer)
        self.refused(self.b, peer)
        self.assertIn(coach, self.listed(self.a))
        self.assertEqual(self.open(self.a, kind='group'), self.open(self.d, kind='group'))
        # Moving back restores the earlier conversation.
        move(1, group_id='G1')
        self.assertIn(peer, self.listed(self.b))

    def test_unconfirmed_move_keeps_the_learner_where_they_were(self):
        thread = self.open(self.a, kind='group')
        move(1, group_name='Group nobody can find')
        self.assertEqual(self.listed(self.a)[thread]['name'], 'Group A')
        self.assertEqual(self.get(self.a, 'session/').json()['groupName'], 'Group A')
        self.assertEqual(self.say(self.a, thread).status_code, 201)

    def test_learner_without_a_group_keeps_the_coach_chat(self):
        for value in (None, '', '  '):
            move(1, group_id=value)
            directory = self.get(self.a, 'directory/').json()
            self.assertEqual((directory['people'], directory['groups']), ([], []))
            self.assertEqual(directory['coach']['id'], '900')
            self.assertEqual(self.post(self.a, 'threads/', {'kind': 'group'}).status_code, 403)
            self.assertEqual(self.post(self.a, 'threads/', {'kind': 'peer', 'recipientId': '2'}).status_code, 403)
            self.assertEqual(self.say(self.a, self.open(self.a, kind='coach')).status_code, 201)
        move(2, group_id=None)  # two learners without a group are not classmates
        self.assertEqual(self.post(self.a, 'threads/', {'kind': 'peer', 'recipientId': '2'}).status_code, 403)

    def test_withdrawn_learner_loses_access(self):
        group, peer = self.open(self.a, kind='group'), self.open(self.a, kind='peer', recipientId='2')
        move(1, lifecycle_status='withdrawn')
        self.assertEqual(self.get(self.a, 'threads/').status_code, 403)
        self.assertEqual(self.say(self.a, group).status_code, 403)
        self.refused(self.b, peer)
        self.assertEqual(self.get(self.b, 'directory/').json()['people'], [])
        self.assertIn(group, self.listed(self.b))

    def test_former_and_ambiguous_coaches_are_refused(self):
        group, private = self.open(self.a, kind='group'), self.open(self.a, kind='coach')
        StaffUser.objects.filter(pk=900).update(access='tutor')
        self.assertEqual(self.get(self.coach1, f'threads/{group}/messages/').status_code, 403)
        self.assertEqual(self.get(self.a, f'threads/{private}/messages/').status_code, 409)
        StaffUser.objects.filter(pk=900).update(access='coach')
        self.coach(902, email=' COACH900@example.test ')
        self.refused(self.coach1, group)
        self.assertIsNone(self.get(self.a, 'directory/').json()['coach'])
        self.assertEqual(self.say(self.a, group).status_code, 201)

    def test_duplicate_active_profile_gives_no_access(self):
        LearnerProfile.objects.create(id=70_000, enrolment_id=1, lifecycle_status='active', full_name='Duplicate',
                                      email='duplicate@example.test', group_id='G1')
        self.assertEqual(self.get(self.a, 'session/').status_code, 403)

    def test_guessed_conversation_is_refused(self):
        self.assertEqual(self.get(self.a, f'threads/{uuid.uuid4()}/messages/').status_code, 403)

    def test_retry_saves_one_message(self):
        thread, other = self.open(self.a, kind='group'), self.open(self.a, kind='coach')
        reference = str(uuid.uuid4())
        first = self.say(self.a, thread, 'Once', reference)
        again = self.say(self.a, thread, 'Once', reference)
        self.assertEqual((first.status_code, again.status_code), (201, 200))
        self.assertEqual(first.json(), again.json())
        self.assertEqual(self.listed(self.a)[thread]['lastMessage']['id'], first.json()['id'])
        self.assertEqual(self.say(self.a, thread, 'Changed', reference).status_code, 409)
        self.assertEqual(self.say(self.a, other, 'Once', reference).status_code, 409)
        self.assertEqual(self.say(self.b, thread, 'Mine', reference).status_code, 201)
        self.assertEqual(Message.objects.count(), 2)

    def test_reply_quotes_a_message_in_the_same_conversation(self):
        thread, private = self.open(self.a, kind='group'), self.open(self.b, kind='coach')
        question = self.say(self.a, thread, 'س' * 300).json()
        secret = self.say(self.b, private, 'Private').json()
        reference = str(uuid.uuid4())
        answer = self.say(self.b, thread, 'Yes', reference, replyTo=question['id'])
        self.assertEqual(answer.status_code, 201)
        quote = {'id': question['id'], 'body': 'س' * 200, 'deleted': False, 'imageCount': 0, 'voice': None, 'file': None, 'sender': 'Learner 1', 'isMine': False}
        self.assertEqual(answer.json()['replyTo'], quote)
        self.assertEqual([row['replyTo'] for row in self.get(self.a, f'threads/{thread}/messages/').json()['messages']],
                         [None, {**quote, 'isMine': True}])
        # A retry must be for the same reply.
        self.assertEqual(self.say(self.b, thread, 'Yes', reference, replyTo=question['id']).json(), answer.json())
        self.assertEqual(self.say(self.b, thread, 'Yes', reference).status_code, 409)
        # Not even from somebody who can read both conversations, and never copied to the group.
        for wrong in (secret['id'], 999_999, 'x', -1, True, {}):
            self.assertEqual(self.say(self.b, thread, 'Look', replyTo=wrong).status_code, 400, wrong)
        self.assertEqual(self.say(self.b, thread, 'No quote', replyTo=None).status_code, 201)
        self.assertEqual(Message.objects.count(), 4)

    def test_deleted_message_is_hidden_everywhere_but_kept(self):
        thread = self.open(self.a, kind='group')
        message = self.say(self.a, thread, 'Regretted').json()['id']
        self.say(self.b, thread, 'Reply', replyTo=message)
        self.say(self.a, thread, 'Also regretted', replyTo=message)
        last = self.listed(self.b)[thread]['lastMessage']['id']
        for account in (self.b, self.coach1, self.c):
            self.assertEqual(self.delete(account, message).status_code, 403)
        self.assertEqual(self.delete(self.a, 999_999).status_code, 403)
        self.assertEqual(self.clients[self.a.pk].delete(f'{BASE}messages/{message}/').status_code, 403)
        for item in (message, last, last):  # the second time changes nothing
            answer = self.delete(self.a, item)
            self.assertEqual((answer.status_code, answer.json()['body'], answer.json()['deleted']), (200, '', True))
        page = self.get(self.b, f'threads/{thread}/messages/')
        self.assertEqual([row['deleted'] for row in page.json()['messages']], [True, False, True])
        self.assertEqual(page.json()['messages'][1]['replyTo'], {'id': message, 'body': '', 'deleted': True, 'imageCount': 0, 'voice': None, 'file': None, 'sender': 'Learner 1', 'isMine': False})
        self.assertIsNone(page.json()['messages'][2]['replyTo'])
        listing = self.get(self.b, 'threads/')
        self.assertTrue(next(row for row in listing.json()['threads'] if row['id'] == thread)['lastMessage']['deleted'])
        self.assertNotIn(b'egretted', page.content + listing.content)
        self.assertEqual(Message.objects.get(pk=message).body, 'Regretted')

    def test_only_a_recent_message_in_an_open_conversation_can_be_deleted(self):
        thread = self.open(self.a, kind='group')
        old, recent = (self.say(self.a, thread).json()['id'] for _ in range(2))
        Message.objects.filter(pk=old).update(created_at=timezone.now() - timedelta(minutes=61))
        Message.objects.filter(pk=recent).update(created_at=timezone.now() - timedelta(minutes=59))
        self.assertEqual(self.delete(self.a, old).status_code, 409)
        move(1, group_id='G3')
        self.assertEqual(self.delete(self.a, recent).status_code, 403)
        move(1, group_id='G1')
        self.assertEqual(self.delete(self.a, recent).status_code, 200)
        self.assertEqual(Message.objects.filter(deleted_at=None).count(), 1)

    def test_seen_when_everyone_else_has_read(self):
        thread = self.open(self.a, kind='group')
        first = self.say(self.a, thread, 'One').json()['id']
        seen = lambda account: self.listed(account)[thread]['seenThrough']
        self.assertEqual(seen(self.a), 0)
        self.read(self.b, thread, first)
        self.assertEqual(seen(self.a), 0)  # the coach has not read it
        self.read(self.coach1, thread, first)
        self.assertEqual((seen(self.a), seen(self.b)), (first, 0))
        second = self.say(self.a, thread, 'Two').json()['id']
        self.read(self.b, thread, second)
        self.assertEqual(seen(self.a), first)
        # Only people in the group now count.
        move(2, group_id='G3')
        self.read(self.coach1, thread, second)
        self.assertEqual(seen(self.a), second)
        private = self.open(self.a, kind='coach')
        message = self.say(self.a, private).json()['id']
        self.read(self.a, private, message)
        self.assertEqual(self.listed(self.a)[private]['seenThrough'], 0)
        self.read(self.coach1, private, message)
        self.assertEqual(self.listed(self.a)[private]['seenThrough'], message)

    def test_message_limits(self):
        thread = self.open(self.a, kind='group')
        self.assertEqual(self.say(self.a, thread, 'ع' * 4000).status_code, 201)
        for text in ('x' * 4001, '   ', 'a\x00b', 5, None):
            self.assertEqual(self.say(self.a, thread, text).status_code, 400, repr(text)[:20])
        for extra in ({'senderId': 2}, {'accountId': 2}):
            data = {'body': 'x', 'clientId': str(uuid.uuid4()), **extra}
            self.assertEqual(self.post(self.a, f'threads/{thread}/messages/', data).status_code, 400)
        self.assertEqual(self.say(self.a, thread, 'x', 'not-a-uuid').status_code, 400)
        for data in ({}, {'kind': 'cohort'}, {'kind': 'peer', 'recipientId': '9' * 40}, {'kind': 'peer', 'recipientId': '-1'},
                     {'kind': 'group', 'groupId': 7}, [], {'kind': 'coach', 'recipientId': '2'}):
            self.assertEqual(self.post(self.a, 'threads/', data).status_code, 400, data)

    def test_thirty_messages_a_minute(self):
        thread = self.open(self.a, kind='group')
        reference = str(uuid.uuid4())
        self.say(self.a, thread, 'First', reference)
        for index in range(29):
            self.assertEqual(self.say(self.a, thread, str(index)).status_code, 201)
        self.assertEqual(self.say(self.a, thread).status_code, 429)
        self.assertEqual(self.say(self.a, thread, 'First', reference).status_code, 200)
        self.assertEqual(self.say(self.b, thread).status_code, 201)
        Message.objects.update(created_at=timezone.now() - timedelta(minutes=2))
        self.assertEqual(self.say(self.a, thread).status_code, 201)

    def test_older_messages_and_unread_counts(self):
        thread, other = self.open(self.a, kind='group'), self.open(self.c, kind='group')
        rows = Message.objects.bulk_create(Message(
            thread_id=thread, account_id=self.a.pk, sender_name='Learner 1', sender_role='learner', body=str(index),
            client_id=uuid.uuid4()) for index in range(120))
        seen, before, sizes = [], '', []
        while before is not None:
            page = self.get(self.b, f'threads/{thread}/messages/?before={before}').json()
            seen, before = [row['id'] for row in page['messages']] + seen, page['before']
            sizes.append(len(page['messages']))
        self.assertEqual((sizes, seen), ([50, 50, 20], [row.pk for row in rows]))
        self.assertEqual(self.listed(self.b)[thread]['unread'], 120)
        self.assertEqual(self.post(self.b, f'threads/{thread}/read/', {'messageId': rows[99].pk}).json(), {'readThrough': rows[99].pk})
        self.assertEqual(self.post(self.b, f'threads/{thread}/read/', {'messageId': rows[5].pk}).json(), {'readThrough': rows[99].pk})
        self.assertEqual(self.listed(self.b)[thread]['unread'], 20)
        foreign = self.say(self.c, other).json()['id']
        self.assertEqual(self.post(self.b, f'threads/{thread}/read/', {'messageId': foreign}).status_code, 400)
        self.assertEqual(ReadCursor.objects.count(), 1)

    def test_signed_out_requests(self):
        thread = self.open(self.a, kind='group')
        self.assertEqual(Client().get(BASE + 'threads/').status_code, 401)
        self.assertEqual(Client().post(BASE + 'threads/', {'kind': 'group'}, content_type='application/json',
                                       headers={'X-Requested-With': 'XMLHttpRequest'}).status_code, 401)
        revoke_session(self.sessions[self.a.pk])
        self.assertEqual(self.get(self.a, f'threads/{thread}/messages/').status_code, 401)

    def test_other_staff_and_employers_are_refused(self):
        tutor = self.coach(903, access='tutor')
        employer = self.sign_in(LoginAccount.objects.create(
            subject_type='employer', subject_id=1, role='employer', email='employer@example.test'))
        for account in (tutor, employer):
            self.assertEqual(self.get(account, 'threads/').status_code, 403)

    def test_cross_site_writes_are_refused(self):
        client = self.clients[self.a.pk]
        self.assertEqual(client.post(BASE + 'threads/', {'kind': 'group'}, content_type='application/json').status_code, 403)
        self.assertEqual(self.post(self.a, 'threads/', {'kind': 'group'}, Origin='https://other.example').status_code, 403)
        self.assertEqual(self.post(self.a, 'threads/', {'kind': 'group'}, Origin='http://testserver').status_code, 200)
        with override_settings(CSRF_TRUSTED_ORIGINS=['https://site.example']):
            self.assertEqual(self.post(self.a, 'threads/', {'kind': 'group'}, Origin='https://site.example').status_code, 200)
            self.assertEqual(self.post(self.a, 'threads/', {'kind': 'group'}, Origin='https://other.example').status_code, 403)

    def test_switched_off_and_never_beside_the_old_chat(self):
        with override_settings(MESSAGING_ENABLED=False):
            self.assertEqual(self.get(self.a, 'threads/').status_code, 503)
            self.assertEqual(one_chat_only(None), [])
        self.assertEqual(one_chat_only(None), [])
        with override_settings(KBC_MOBILE_COMMS_ENABLED=True):
            self.assertEqual([item.id for item in one_chat_only(None)], ['messaging.E001'])

    def test_a_trial_is_only_open_to_the_people_named(self):
        everyone = self.open(self.a, kind='group')
        self.say(self.a, everyone, 'Before the trial')
        self.assertEqual(self.get(self.b, 'access/').json(), {'open': True, 'reviewer': False, 'files': False})
        coach_sign_in = LoginAccount.objects.get(pk=self.coach1.pk).email
        LoginAccount.objects.filter(pk=self.a.pk).update(email=' Learner1@Example.test ')
        with override_settings(MESSAGING_TESTERS={'learner1@example.test', coach_sign_in}):
            for account, is_open in ((self.a, True), (self.coach1, True), (self.b, False)):
                self.assertEqual(self.get(account, 'access/').json(), {'open': is_open, 'reviewer': False, 'files': False})
                for path in ('session/', 'directory/', 'threads/', f'threads/{everyone}/messages/', 'realtime/'):
                    self.assertEqual(self.get(account, path).status_code, 200 if is_open else 503, path)
            self.assertEqual(self.say(self.b, everyone).status_code, 503)
            # Nobody else is listed, counted, or can be written to.
            listed = self.get(self.a, 'directory/').json()
            self.assertEqual((listed['people'], [group['memberCount'] for group in listed['groups']]), ([], [2]))
            self.assertEqual([person['id'] for person in self.get(self.coach1, 'directory/').json()['people']], [str(self.a.subject_id)])
            self.assertEqual(self.post(self.a, 'threads/', {'kind': 'peer', 'recipientId': str(self.b.subject_id)}).status_code, 403)
            self.assertEqual(self.say(self.a, everyone, 'During').status_code, 201)
        with override_settings(MESSAGING_TESTERS={'learner1@example.test'}):  # their coach is not in the trial
            self.assertIsNone(self.get(self.a, 'directory/').json()['coach'])
        with override_settings(MESSAGING_TESTERS=set()):  # switched on, but nobody named
            self.assertEqual(self.get(self.a, 'access/').json(), {'open': False, 'reviewer': False, 'files': False})
            self.assertEqual(self.get(self.a, 'threads/').status_code, 503)
        with override_settings(MESSAGING_ENABLED=False):
            self.assertEqual(self.get(self.a, 'access/').json(), {'open': False, 'reviewer': False, 'files': False})
        self.assertEqual(Client().get(BASE + 'access/').status_code, 401)

    def test_search_covers_the_whole_conversation_for_members_only(self):
        thread, private = self.open(self.a, kind='group'), self.open(self.a, kind='coach')
        first = self.say(self.a, thread, 'The Deadline is 100% final').json()['id']
        arabic = self.say(self.b, thread, 'موعد التسليم بكرة').json()['id']
        self.say(self.a, private, 'Deadline in private')
        gone = self.say(self.a, thread, 'deadline withdrawn').json()['id']
        self.delete(self.a, gone)
        find = lambda account, text, **extra: self.post(account, f'threads/{thread}/search/', {'text': text, **extra})
        [found] = find(self.b, ' deadline ').json()['messages']
        self.assertEqual((found['id'], found['body'], found['isMine'], found['sender']), (first, 'The Deadline is 100% final', False, 'Learner 1'))
        self.assertEqual([row['id'] for row in find(self.coach1, 'التسليم').json()['messages']], [arabic])
        self.assertEqual([len(find(self.b, text).json()['messages']) for text in ('0%', '%%', '__', 'nothing')], [1, 0, 0, 0])
        for data in ({}, {'text': 'x'}, {'text': '  x  '}, {'text': 'x' * 101}, {'text': 5}, {'text': 'ab', 'before': 'z'}, {'text': 'ab', 'q': 1}):
            self.assertEqual(self.post(self.b, f'threads/{thread}/search/', data).status_code, 400, data)
        self.assertEqual(find(self.c, 'deadline').status_code, 403)

    def test_going_straight_to_an_old_message(self):
        thread = self.open(self.a, kind='group')
        Message.objects.bulk_create([Message(thread_id=thread, account_id=self.a.pk, sender_name='Learner 1', sender_role='learner',
                                             body=f'Note {number}', client_id=uuid.uuid4()) for number in range(200)])
        ids = list(Message.objects.order_by('id').values_list('id', flat=True))
        page = lambda query: self.get(self.b, f'threads/{thread}/messages/?{query}').json()
        old = page(f'before={ids[150]}&through={ids[30]}')
        self.assertEqual(([row['id'] for row in old['messages']], old['before']), (ids[20:150], ids[20]))
        near = page(f'before={ids[150]}&through={ids[149]}')
        self.assertEqual((len(near['messages']), page(f'through={ids[0]}')['before']), (50, None))
        with patch('messaging.views.LONG_PAGE', 60):
            self.assertEqual(len(page(f'through={ids[0]}')['messages']), 60)
        results = self.post(self.b, f'threads/{thread}/search/', {'text': 'note'}).json()
        more = self.post(self.b, f'threads/{thread}/search/', {'text': 'note', 'before': results['before']}).json()
        self.assertEqual([row['id'] for row in results['messages'] + more['messages']], ids[:99:-1])

    def test_mute_is_personal_and_changes_nothing_else(self):
        thread = self.open(self.a, kind='group')
        self.assertFalse(self.listed(self.b)[thread]['muted'])
        self.assertEqual(self.post(self.b, f'threads/{thread}/mute/', {'muted': True}).json(), {'muted': True})
        message = self.say(self.a, thread).json()['id']
        mine, other = self.listed(self.b)[thread], self.listed(self.a)[thread]
        self.assertEqual((mine['muted'], mine['unread'], other['muted'], other['seenThrough']), (True, 1, False, 0))
        self.read(self.b, thread, message)
        self.assertEqual((self.listed(self.b)[thread]['muted'], self.listed(self.b)[thread]['unread']), (True, 0))
        self.post(self.b, f'threads/{thread}/mute/', {'muted': False})
        self.assertEqual((self.listed(self.b)[thread]['muted'], self.listed(self.b)[thread]['unread']), (False, 0))
        for data in ({}, {'muted': 1}, {'muted': 'yes'}, {'muted': True, 'accountId': 1}):
            self.assertEqual(self.post(self.b, f'threads/{thread}/mute/', data).status_code, 400, data)
        self.assertEqual(self.post(self.c, f'threads/{thread}/mute/', {'muted': True}).status_code, 403)

    def test_favourites_are_personal(self):
        thread = self.open(self.a, kind='group')
        self.post(self.b, f'threads/{thread}/mute/', {'muted': True})
        self.assertEqual(self.post(self.b, f'threads/{thread}/favourite/', {'favourite': True}).json(), {'favourite': True})
        mine, other = self.listed(self.b)[thread], self.listed(self.a)[thread]
        self.assertEqual((mine['favourite'], mine['muted'], other['favourite'], other['muted']), (True, True, False, False))
        self.post(self.b, f'threads/{thread}/favourite/', {'favourite': False})
        self.assertEqual((self.listed(self.b)[thread]['favourite'], self.listed(self.b)[thread]['muted']), (False, True))
        for data in ({}, {'favourite': 1}, {'favourite': True, 'muted': True}):
            self.assertEqual(self.post(self.b, f'threads/{thread}/favourite/', data).status_code, 400, data)
        self.assertEqual(self.post(self.c, f'threads/{thread}/favourite/', {'favourite': True}).status_code, 403)

    def react(self, account, message, emoji):
        return self.post(account, f'messages/{message}/reaction/', {'emoji': emoji})

    def test_one_reaction_each_which_can_be_changed_and_taken_back(self):
        thread = self.open(self.a, kind='group')
        message, other = (self.say(self.a, thread).json() for _ in range(2))
        self.assertEqual((message['reactions'], message['reactionsVersion']), ([], 0))
        self.react(self.b, message['id'], '😂')
        self.react(self.b, message['id'], '👍')
        self.react(self.b, message['id'], '👍')  # no change
        answer = self.react(self.coach1, message['id'], '👍').json()
        self.assertEqual(answer, {'reactions': [{'emoji': '👍', 'count': 2, 'mine': True, 'names': ['Learner 2']}], 'reactionsVersion': 3})
        answer = self.react(self.a, message['id'], '❤️').json()  # one's own message too
        self.assertEqual([(row['emoji'], row['count'], row['mine'], row['names']) for row in answer['reactions']],
                         [('👍', 2, False, ['Learner 2', 'Coach 900']), ('❤️', 1, True, [])])
        rows = self.get(self.b, f'threads/{thread}/messages/').json()['messages']
        self.assertEqual([[(row['emoji'], row['mine']) for row in item['reactions']] for item in rows], [[('👍', True), ('❤️', False)], []])
        self.assertEqual([row['emoji'] for row in self.react(self.b, message['id'], None).json()['reactions']], ['👍', '❤️'])
        self.assertEqual(self.listed(self.b)[thread]['unread'], 2)  # not a message
        for data in ({}, {'emoji': '💩'}, {'emoji': 'hello'}, {'emoji': ''}, {'emoji': 1}, {'emoji': ['👍']}, {'emoji': '👍', 'name': 'x'}):
            self.assertEqual(self.post(self.b, f'messages/{other["id"]}/reaction/', data).status_code, 400, data)

    def test_reactions_follow_the_rules_of_the_conversation(self):
        group, private = self.open(self.a, kind='group'), self.open(self.a, kind='peer', recipientId=str(self.b.subject_id))
        message, secret = self.say(self.a, group, 'Hello').json()['id'], self.say(self.a, private, 'Hi').json()['id']
        self.assertEqual(self.react(self.c, message, '👍').status_code, 403)
        self.assertEqual(self.react(self.coach1, secret, '👍').status_code, 403)
        self.assertEqual(self.react(self.a, 999_999, '👍').status_code, 403)
        self.assertEqual(self.react(self.b, secret, '👍').status_code, 200)
        self.post(self.a, 'blocks/', {'recipientId': str(self.b.subject_id)})
        self.assertEqual(self.react(self.b, secret, '😂').status_code, 403)
        self.assertEqual(self.react(self.b, secret, None).json()['reactions'], [])  # taking one back is allowed
        self.react(self.b, message, '😢')
        self.assertEqual(self.delete(self.a, message).json()['reactions'], [])
        self.assertEqual(self.react(self.b, message, '👍').status_code, 409)
        self.assertEqual(self.get(self.b, f'threads/{group}/messages/').json()['messages'][0]['reactions'], [])
        move(2, group_id='G3')
        self.assertEqual(self.react(self.b, message, None).status_code, 403)
        fresh = self.say(self.a, group).json()['id']
        with patch('messaging.views.REACTIONS_PER_MINUTE', 3):
            cache.clear()
            self.assertEqual([self.react(self.a, fresh, emoji).status_code for emoji in ('👍', None, '👍', None)], [200, 200, 200, 429])

    def test_query_count_does_not_grow_with_the_caseload(self):
        def measure():
            totals = []
            for path in ('threads/', 'directory/'):
                with CaptureQueriesContext(connections['default']) as main, \
                        CaptureQueriesContext(connections['enrolment']) as people:
                    self.get(self.coach1, path)
                totals.append(len(main) + len(people))
            return (len(self.listed(self.coach1)), *totals)

        def grow(start, total):
            for number in range(start, start + total):
                group = f'G{number % 5 + 10}'
                self.learner(number, group)
                Thread.objects.get_or_create(key=f'group:{group}', defaults={'kind': 'group', 'group_id': group})
                thread = Thread.objects.create(key=f'coach:{number}:900', kind='coach', learner_a=number, coach_id=900)
                message = Message.objects.create(thread=thread, account_id=number, sender_name='Learner', body='Hello',
                                                 sender_role='learner', client_id=uuid.uuid4())
                Thread.objects.filter(pk=thread.pk).update(last_message_id=message.pk)

        grow(100, 5)
        small = measure()
        grow(200, 55)
        large = measure()
        print(f'\n  coach list: {small[0]} chats {small[1]} queries -> {large[0]} chats {large[1]} queries; '
              f'directory {small[2]} -> {large[2]} queries')
        self.assertGreater(large[0], small[0] + 50)
        self.assertEqual(small[1:], large[1:])


@unittest.skipUnless(getattr(settings, 'MESSAGING_TEST_ISOLATED', False), 'Run messaging.run_postgres_tests')
class SimultaneousTests(People):
    """Two requests at once, each on its own connection."""

    def setUp(self):
        super().setUp()
        self.group('G1', 'Group A')
        self.coach(900)
        self.a, self.b = self.learner(1, 'G1'), self.learner(2, 'G1')

    def test_reactions_at_the_same_moment_are_all_kept(self):
        thread = self.open(self.a, kind='group')
        message = self.say(self.a, thread).json()['id']
        answers = self.together(*[lambda account=account: self.post(account, f'messages/{message}/reaction/', {'emoji': '👍'})
                                  for account in (self.a, self.b, self.a, self.b)])
        self.assertEqual(answers, [200] * 4)
        row = self.get(self.a, f'threads/{thread}/messages/').json()['messages'][0]
        self.assertEqual((row['reactions'][0]['count'], row['reactionsVersion']), (2, 2))

    def together(self, *calls):
        barrier = Barrier(len(calls))

        def run(call):
            try:
                barrier.wait(10)
                return call().status_code
            finally:
                connections.close_all()
        with ThreadPoolExecutor(len(calls)) as pool:
            return sorted(pool.map(run, calls))

    def test_same_message_twice(self):
        thread, reference = self.open(self.a, kind='group'), str(uuid.uuid4())
        self.assertEqual(self.together(*[lambda: self.say(self.a, thread, 'Once', reference)] * 2), [200, 201])
        self.assertEqual(Message.objects.count(), 1)

    def test_last_allowed_message(self):
        thread = self.open(self.a, kind='group')
        for index in range(29):
            self.say(self.a, thread, str(index))
        self.assertEqual(self.together(*[lambda: self.say(self.a, thread)] * 2), [201, 429])

    def test_both_learners_open_the_same_chat(self):
        self.assertEqual(self.together(lambda: self.post(self.a, 'threads/', {'kind': 'peer', 'recipientId': '2'}),
                                       lambda: self.post(self.b, 'threads/', {'kind': 'peer', 'recipientId': '1'})), [200, 200])
        self.assertEqual(Thread.objects.count(), 1)

    def test_access_removed_while_a_message_is_being_sent(self):
        thread = self.open(self.a, kind='group')
        from . import views
        real = views.send

        def moved_first(*args):
            move(1, group_id='G9')
            return real(*args)
        with patch.object(views, 'send', moved_first):
            self.assertEqual(self.say(self.a, thread).status_code, 403)
        self.assertEqual(Message.objects.count(), 0)
