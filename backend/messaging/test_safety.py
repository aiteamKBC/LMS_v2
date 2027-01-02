"""Reports, blocks and who may review. Synthetic people only.

Needs PostgreSQL: python -m messaging.run_postgres_tests messaging.test_safety
"""
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch

from django.conf import settings
from django.db import connections
from django.test import Client, override_settings

from . import test_messaging as chat
from . import views
from .models import Block, Message, Report


@unittest.skipUnless(getattr(settings, 'MESSAGING_TEST_ISOLATED', False), 'Run messaging.run_postgres_tests')
class SafetyTests(chat.People):
    def setUp(self):
        super().setUp()
        self.group('G1', 'Group A')
        self.group('G2', 'Group B')
        self.tutor, self.reviewer = self.coach(900), self.coach(800, access='enrolment')
        self.enterContext(override_settings(MESSAGING_REPORT_REVIEWERS={'login800@example.test'}))
        self.a, self.b, self.c = self.learner(1, 'G1'), self.learner(2, 'G1', kind='commercial'), self.learner(3, 'G2')

    def delete(self, account, path):
        return self.clients[account.pk].delete(chat.BASE + path, headers={'X-Requested-With': 'XMLHttpRequest'})

    def report(self, account, message, **data):
        return self.post(account, f'messages/{message}/report/', {'reason': 'spam', **data})

    def block(self, account, number):
        return self.post(account, 'blocks/', {'recipientId': str(number)})

    # --- reports ---------------------------------------------------------

    def test_report_keeps_a_copy_and_is_made_once(self):
        thread = self.open(self.a, kind='group')
        message = self.say(self.a, thread, 'Reported text').json()['id']
        first = self.report(self.b, message, reason='bullying', note=' Please look ')
        again = self.report(self.b, message)
        self.assertEqual((first.status_code, again.status_code, first.json()), (201, 200, again.json()))
        self.assertEqual(self.report(self.tutor, message).status_code, 201)
        row = Report.objects.get(account_id=self.b.pk)
        self.assertEqual((row.body, row.reason, row.note, row.reporter_name), ('Reported text', 'bullying', 'Please look', 'Learner 2'))
        self.assertEqual(Report.objects.count(), 2)

    def test_deleted_message_can_still_be_reported_with_its_text(self):
        thread = self.open(self.a, kind='group')
        message = self.say(self.a, thread, 'Unkind words').json()['id']
        self.assertEqual(self.delete(self.a, f'messages/{message}/').status_code, 200)
        answer = self.report(self.b, message)
        self.assertEqual(answer.status_code, 201)
        self.assertNotIn(b'Unkind', answer.content)  # the text goes to the reviewer only
        self.assertEqual(self.get(self.reviewer, 'reports/').json()['reports'][0]['message']['body'], 'Unkind words')

    def test_only_a_readable_message_can_be_reported(self):
        thread = self.open(self.a, kind='peer', recipientId='2')
        message = self.say(self.a, thread).json()['id']
        for outsider in (self.c, self.tutor):
            self.assertEqual(self.report(outsider, message).status_code, 403)
        self.assertEqual(self.report(self.b, message + 99).status_code, 403)
        self.assertEqual(self.report(self.a, message).status_code, 400)
        for bad in ({'reason': 'x'}, {'reason': []}, {'note': 'x' * 501}, {'note': None}, {'accountId': 1}):
            self.assertEqual(self.report(self.b, message, **bad).status_code, 400, bad)
        chat.move(2, group_id='G2')
        self.assertEqual(self.report(self.b, message).status_code, 403)
        self.assertEqual(Client().post(f'{chat.BASE}messages/{message}/report/', {}, content_type='application/json',
                                       headers={'X-Requested-With': 'XMLHttpRequest'}).status_code, 401)
        self.assertEqual(Report.objects.count(), 0)

    def test_reviewer_reads_and_closes(self):
        thread = self.open(self.a, kind='group')
        message = self.say(self.a, thread, 'Bad').json()['id']
        self.report(self.b, message, note='Why')
        [item] = self.get(self.reviewer, 'reports/').json()['reports']
        self.assertEqual((item['message']['body'], item['message']['sender'], item['reportedBy'], item['note']),
                         ('Bad', 'Learner 1', 'Learner 2', 'Why'))
        self.assertEqual(item['conversation'], {'kind': 'group', 'group': 'Group A'})
        closed = self.post(self.reviewer, f'reports/{item["id"]}/close/', {}).json()
        self.assertEqual((closed['closedBy'], self.post(self.reviewer, f'reports/{item["id"]}/close/', {}).json()), ('Coach 800', closed))
        self.assertEqual(self.get(self.reviewer, 'reports/').json(), {'reports': [], 'before': None})
        self.assertEqual(self.get(self.reviewer, 'reports/?status=closed').json()['reports'], [closed])
        self.assertEqual(self.get(self.reviewer, 'reports/?status=x').status_code, 400)
        self.assertEqual(self.post(self.reviewer, 'reports/999999/close/', {}).status_code, 404)

    def test_everyone_else_is_refused(self):
        thread = self.open(self.a, kind='group')
        self.report(self.b, self.say(self.a, thread).json()['id'])
        path = f'reports/{Report.objects.get().pk}/close/'
        admin = self.coach(801, access='super-admin')
        for account in (self.a, self.b, self.tutor, admin):
            self.assertEqual(self.get(account, 'reports/').status_code, 403)
            self.assertEqual(self.post(account, path, {}).status_code, 403)
        self.assertEqual(Client().get(chat.BASE + 'reports/').status_code, 401)
        reviewer = lambda account: self.get(account, 'access/').json()['reviewer']
        self.assertEqual([reviewer(account) for account in (self.reviewer, self.a)], [True, False])
        with override_settings(MESSAGING_REPORT_REVIEWERS=set()):  # nobody named yet
            self.assertEqual(self.get(self.reviewer, 'reports/').status_code, 403)
        with override_settings(MESSAGING_REPORT_REVIEWERS={'learner1@example.test'}):  # never a learner
            self.assertEqual(self.get(self.a, 'reports/').status_code, 403)
        self.assertIsNone(Report.objects.get().closed_at)

    def test_reviewer_cannot_close_a_report_about_themselves(self):
        thread = self.open(self.tutor, kind='group', groupId='G1')
        self.report(self.a, self.say(self.tutor, thread).json()['id'])
        with override_settings(MESSAGING_REPORT_REVIEWERS={'login900@example.test'}):
            self.assertEqual(self.post(self.tutor, f'reports/{Report.objects.get().pk}/close/', {}).status_code, 403)

    def test_report_pages(self):
        thread = self.open(self.a, kind='group')
        rows = Message.objects.bulk_create(Message(thread_id=thread, account_id=self.a.pk, sender_name='L', sender_role='learner',
                                                   body='x', client_id=uuid.uuid4()) for _ in range(60))
        Report.objects.bulk_create(Report(message=row, account_id=self.b.pk, reason='spam', body='x') for row in rows)
        first = self.get(self.reviewer, 'reports/').json()
        rest = self.get(self.reviewer, f'reports/?before={first["before"]}').json()
        self.assertEqual((len(first['reports']), len(rest['reports']), rest['before']), (50, 10, None))

    # --- blocks ----------------------------------------------------------

    def test_block_stops_both_and_keeps_history(self):
        thread = self.open(self.a, kind='peer', recipientId='2')
        group, coach = self.open(self.a, kind='group'), self.open(self.a, kind='coach')
        reference = str(uuid.uuid4())
        self.say(self.a, thread, 'Before', reference)
        self.assertTrue(self.listed(self.a)[thread]['canSend'])
        self.assertEqual([self.block(self.b, 1).status_code for _ in range(2)], [201, 200])
        for account in (self.a, self.b):
            self.assertEqual(self.say(account, thread).status_code, 403)
            self.assertEqual(len(self.get(account, f'threads/{thread}/messages/').json()['messages']), 1)
            self.assertFalse(self.listed(account)[thread]['canSend'])
            self.assertEqual(self.say(account, group).status_code, 201)
        self.assertEqual(self.say(self.a, thread, 'Before', reference).status_code, 200)  # already saved
        self.assertEqual(self.say(self.a, coach).status_code, 201)
        self.assertEqual([self.listed(account)[thread]['blockedByMe'] for account in (self.a, self.b)], [False, True])
        self.assertTrue(self.listed(self.a)[group]['canSend'])
        self.assertEqual(self.get(self.a, 'blocks/').json(), {'blocks': []})
        [item] = self.get(self.b, 'blocks/').json()['blocks']
        self.assertEqual((item['id'], item['name']), ('1', 'Learner 1'))
        # Each side removes only its own block.
        self.assertEqual(self.block(self.a, 2).status_code, 201)
        self.assertEqual(self.delete(self.b, 'blocks/1/').status_code, 200)
        self.assertEqual(self.say(self.b, thread).status_code, 403)
        self.assertEqual(self.delete(self.a, 'blocks/2/').status_code, 200)
        self.assertEqual(self.say(self.b, thread).status_code, 201)

    def test_who_can_be_blocked(self):
        for number in (1, 3, 77):  # themselves, another group, nobody
            self.assertEqual(self.block(self.a, number).status_code, 403)
        self.assertEqual(self.block(self.tutor, 1).status_code, 403)
        self.assertEqual(self.get(self.tutor, 'blocks/').status_code, 403)
        self.assertEqual(self.block(self.a, 'x').status_code, 400)
        self.assertEqual(Block.objects.count(), 0)

    def test_block_survives_a_move_and_can_still_be_removed(self):
        self.block(self.a, 2)
        chat.move(1, group_id='G2')
        self.assertEqual(self.get(self.a, 'blocks/').json()['blocks'][0]['name'], 'Learner 2')
        chat.move(2, lifecycle_status='withdrawn')
        self.assertEqual(self.get(self.a, 'blocks/').json()['blocks'][0]['name'], 'Former classmate')
        self.assertEqual(self.delete(self.a, 'blocks/2/').status_code, 200)
        self.assertEqual(Block.objects.count(), 0)

    def test_block_waits_for_a_message_being_saved(self):
        thread = self.open(self.a, kind='peer', recipientId='2')
        saving, finish = Event(), Event()
        real = views.Message.objects.create

        def slow(**values):
            saving.set()
            finish.wait(10)
            return real(**values)

        def run(call):
            try:
                return call().status_code
            finally:
                connections.close_all()
        with ThreadPoolExecutor(2) as pool, patch.object(views.Message.objects, 'create', side_effect=slow):
            sending = pool.submit(run, lambda: self.say(self.a, thread))
            self.assertTrue(saving.wait(10))
            blocking = pool.submit(run, lambda: self.block(self.b, 1))
            with self.assertRaises(TimeoutError):
                blocking.result(0.7)
            finish.set()
            self.assertEqual((sending.result(10), blocking.result(10)), (201, 201))
        self.assertEqual(self.say(self.a, thread).status_code, 403)
        self.assertEqual(Message.objects.count(), 1)
