"""Documents. Files are kept in memory here, not in the LMS file storage.

Needs PostgreSQL: python -m messaging.run_postgres_tests messaging.test_files
"""
import unittest
import uuid
import zipfile
from io import BytesIO
from unittest.mock import patch

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings

from . import files, images
from . import test_messaging as chat
from .models import Message

PDF = b'%PDF-1.7\nsynthetic'


def office(main='word/document.xml', types='<Types/>', **parts):
    output = BytesIO()
    with zipfile.ZipFile(output, 'w') as archive:
        for name, content in {'[Content_Types].xml': types, main: '<x/>', **parts.get('extra', {})}.items():
            archive.writestr(name, content)
    return output.getvalue()


@unittest.skipUnless(getattr(settings, 'MESSAGING_TEST_ISOLATED', False), 'Run messaging.run_postgres_tests')
class FileTests(chat.People):
    def setUp(self):
        super().setUp()
        self.group('G1', 'Group A')
        self.group('G2', 'Group B')
        self.tutor, self.reviewer = self.coach(900), self.coach(800, access='enrolment')
        self.enterContext(override_settings(MESSAGING_REPORT_REVIEWERS={'login800@example.test'}, MESSAGING_FILES_ENABLED=True))
        self.a, self.b, self.c = self.learner(1, 'G1'), self.learner(2, 'G1'), self.learner(3, 'G2')
        self.thread = self.open(self.a, kind='group')

    def attach(self, account, thread, content=PDF, name='plan.pdf', client_id=None, **data):
        return self.clients[account.pk].post(f'{chat.BASE}threads/{thread}/messages/', {
            'clientId': client_id or str(uuid.uuid4()), **data, 'file': SimpleUploadedFile(name, content)},
            headers={'X-Requested-With': 'XMLHttpRequest'})

    def file(self, account, message):
        return self.get(account, f'messages/{message}/file/')

    def test_members_download_what_was_sent(self):
        for name, content in (('plan.pdf', PDF), ('notes.DOCX', office()), ('hours.xlsx', office('xl/workbook.xml')),
                              ('deck.pptx', office('ppt/presentation.xml'))):
            self.assertEqual(self.attach(self.a, self.thread, content, name).status_code, 201, name)
        sent = self.attach(self.a, self.thread, name='خطة "1".pdf', body='Please read').json()
        shown = {'name': 'خطة "1".pdf', 'size': len(PDF)}
        self.assertEqual((sent['file'], sent['body'], sent['images'], sent['voice']), (shown, 'Please read', [], None))
        self.assertEqual(self.get(self.b, f'threads/{self.thread}/messages/').json()['messages'][-1]['file'], shown)
        self.assertEqual(self.listed(self.b)[self.thread]['lastMessage']['file'], shown)
        for account in (self.a, self.b, self.tutor):
            got = self.file(account, sent['id'])
            self.assertEqual((got.status_code, got.content, got['Content-Type'], got['X-Content-Type-Options'], got['Cache-Control']),
                             (200, PDF, 'application/pdf', 'nosniff', 'private, no-store'))
            self.assertEqual(got['Content-Disposition'], "attachment; filename*=UTF-8''%D8%AE%D8%B7%D8%A9%20%221%22.pdf")
        text = self.say(self.b, self.thread, 'Thanks', replyTo=sent['id']).json()
        self.assertEqual((text['replyTo']['file'], text['file']), (shown, None))
        found = self.post(self.b, f'threads/{self.thread}/search/', {'text': 'HOURS'}).json()['messages']
        self.assertEqual([row['file']['name'] for row in found], ['hours.xlsx'])
        self.assertEqual(self.file(self.c, sent['id']).status_code, 403)
        self.assertEqual(self.file(self.b, text['id']).status_code, 403)
        chat.move(2, group_id='G2')
        self.assertEqual(self.file(self.b, sent['id']).status_code, 403)

    def test_bad_uploads_store_nothing(self):
        external = '<Relationship Type="attachedTemplate" Target="https://x.test/a.dotm" TargetMode="External"/>'
        for name, content in (
                ('a.pdf', b''), ('a.pdf', b'<html>'), ('a.exe', b'MZ'), ('a.html', b'<html>'), ('a.doc', b'\xd0\xcf\x11\xe0'), ('a.docm', office()),
                ('a', PDF), ('a.docx', PDF), ('a.docx', office()[:40]), ('a.xlsx', office()), ('a.zip', office()),
                ('a.docx', office(types='application/vnd.ms-word.document.macroEnabled.main+xml')),
                ('a.docx', office(extra={'word/vbaProject.bin': 'x'})), ('a.docx', office(extra={'word/embeddings/oleObject1.bin': 'x'})),
                ('a.xlsx', office('xl/workbook.xml', extra={'xl/activeX/activeX1.xml': 'x'})),
                ('a.docx', office(extra={'word/_rels/settings.xml.rels': external})),
                ('a.docx', office(types='x' * (files.MAX_PART_BYTES + 1)))):
            self.assertEqual(self.attach(self.a, self.thread, content, name).status_code, 400, (name, content[:20]))
        with patch.object(files, 'MAX_BYTES', 5):
            self.assertIn('no larger', self.attach(self.a, self.thread).json()['error'])
        for extra in ({'senderId': '2'}, {'replyTo': '99999'}, {'voice': SimpleUploadedFile('v', b'x')}, {'images': SimpleUploadedFile('i', b'x')}):
            self.assertEqual(self.attach(self.a, self.thread, **extra).status_code, 400, extra)
        self.assertEqual(self.attach(self.c, self.thread).status_code, 403)
        self.assertEqual((self.files, Message.objects.count()), ({}, 0))

    def test_harmless_parts_and_disguised_names(self):
        printer = office('xl/workbook.xml', extra={'xl/printerSettings/printerSettings1.bin': 'x', 'xl/embeddings/Sheet1.xlsx': 'x'})
        self.assertEqual(self.attach(self.a, self.thread, printer, 'a.xlsx').status_code, 201)
        self.assertEqual(files._clean_name('C:\\x\\re\u202eport\n.PDF')[0], 'report.pdf')
        self.assertEqual(len(files._clean_name('n' * 300 + '.pdf')[0]), files.MAX_NAME)

    def test_closed_until_switched_on(self):
        self.assertTrue(self.get(self.a, 'access/').json()['files'])
        sent = self.attach(self.a, self.thread).json()['id']
        with override_settings(MESSAGING_FILES_ENABLED=False):
            self.assertFalse(self.get(self.a, 'access/').json()['files'])
            self.assertEqual((self.attach(self.a, self.thread).status_code, len(self.files)), (503, 1))
            self.assertEqual(self.file(self.b, sent).status_code, 200)

    def test_retry_sends_once(self):
        reference = str(uuid.uuid4())
        with patch.object(images, '_save', side_effect=OSError('down')):
            self.assertEqual(self.attach(self.a, self.thread, client_id=reference).status_code, 503)
        first, again = (self.attach(self.a, self.thread, client_id=reference) for _ in range(2))
        self.assertEqual((first.status_code, again.status_code, first.json()), (201, 200, again.json()))
        self.assertEqual(self.attach(self.a, self.thread, PDF + b'2', client_id=reference).status_code, 409)
        self.assertEqual(self.say(self.a, self.thread, 'Text', reference).status_code, 409)
        self.assertEqual((len(self.files), Message.objects.count()), (1, 1))

    def test_blocked_stores_nothing(self):
        private = self.open(self.a, kind='peer', recipientId='2')
        self.post(self.b, 'blocks/', {'recipientId': '1'})
        self.assertEqual((self.attach(self.a, private).status_code, self.files), (403, {}))

    def test_deleted_file_is_hidden_but_the_reviewer_gets_it(self):
        message = self.attach(self.a, self.thread).json()['id']
        self.assertIsNone(self.delete(self.a, message).json()['file'])
        self.assertIsNone(self.listed(self.b)[self.thread]['lastMessage']['file'])
        for account in (self.a, self.b):
            self.assertEqual(self.file(account, message).status_code, 403)
        report = self.post(self.b, f'messages/{message}/report/', {'reason': 'safety'}).json()['id']
        self.assertEqual(self.get(self.reviewer, 'reports/').json()['reports'][0]['message']['file'], {'name': 'plan.pdf', 'size': len(PDF)})
        self.assertEqual(self.get(self.reviewer, f'reports/{report}/file/').content, PDF)
        self.assertEqual(self.get(self.b, f'reports/{report}/file/').status_code, 403)
        text = self.say(self.a, self.thread).json()['id']
        other = self.post(self.b, f'messages/{text}/report/', {'reason': 'safety'}).json()['id']
        self.assertEqual(self.get(self.reviewer, f'reports/{other}/file/').status_code, 404)
