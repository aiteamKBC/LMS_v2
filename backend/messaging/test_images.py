"""Pictures in messages. They are kept in memory here, not in the LMS file storage.

Needs PostgreSQL: python -m messaging.run_postgres_tests messaging.test_images
"""
import unittest
import uuid
from io import BytesIO
from unittest.mock import patch

from django.conf import settings
from django.test import override_settings
from PIL import Image

from . import images
from . import test_messaging as chat
from .models import Attachment, Message


def picture(size=(40, 20), kind='JPEG', colour='red', **options):
    output = BytesIO()
    Image.new('RGBA' if kind == 'PNG' else 'RGB', size, colour).save(output, format=kind, **options)
    return output.getvalue()


def opened(content):
    return Image.open(BytesIO(content))


@unittest.skipUnless(getattr(settings, 'MESSAGING_TEST_ISOLATED', False), 'Run messaging.run_postgres_tests')
class ImageTests(chat.People):
    def setUp(self):
        super().setUp()
        self.group('G1', 'Group A')
        self.group('G2', 'Group B')
        self.tutor, self.reviewer = self.coach(900), self.coach(800, access='enrolment')
        self.enterContext(override_settings(MESSAGING_REPORT_REVIEWERS={'login800@example.test'}))
        self.a, self.b, self.c = self.learner(1, 'G1'), self.learner(2, 'G1'), self.learner(3, 'G2')
        self.thread = self.open(self.a, kind='group')

    def image(self, account, image_id, query=''):
        return self.get(account, f'images/{image_id}/{query}')

    def test_pictures_reach_members_only(self):
        answer = self.send_images(self.a, self.thread, picture(), picture((3000, 1500), 'PNG'), body=' Look ')
        self.assertEqual(answer.status_code, 201, answer.content)
        first, second = answer.json()['images']
        self.assertEqual((answer.json()['body'], first['width'], first['height'], second['width'], second['height']), ('Look', 40, 20, 2048, 1024))
        self.assertEqual(self.get(self.b, f'threads/{self.thread}/messages/').json()['messages'][0]['images'], [first, second])
        self.assertEqual(self.listed(self.b)[self.thread]['lastMessage']['imageCount'], 2)
        large, small = self.image(self.b, second['id']), self.image(self.tutor, second['id'], '?size=small')
        self.assertEqual((opened(large.content).size, opened(small.content).size), ((2048, 1024), (640, 320)))
        self.assertEqual((large['Content-Type'], large['X-Content-Type-Options'], large['Cache-Control']),
                         ('image/jpeg', 'nosniff', 'private, max-age=86400, immutable'))
        self.assertEqual(self.image(self.c, first['id']).status_code, 403)
        self.assertEqual(self.image(self.b, uuid.uuid4()).status_code, 403)
        chat.move(2, group_id='G2')
        self.assertEqual(self.image(self.b, first['id']).status_code, 403)
        reply = self.say(self.tutor, self.thread, 'Nice', replyTo=answer.json()['id']).json()
        self.assertEqual((reply['replyTo']['imageCount'], reply['images']), (2, []))

    def test_nothing_but_the_picture_is_kept(self):
        exif = Image.Exif()
        exif[0x0112] = 6  # stored on its side
        exif[0x010E] = 'SECRET-NOTE'
        exif.get_ifd(0x8825)[1] = 'N'
        hidden = picture(exif=exif, comment=b'SECRET-NOTE') + b'<script>SECRET-NOTE</script>'
        sent = self.send_images(self.a, self.thread, hidden).json()['images'][0]
        self.assertEqual((sent['width'], sent['height']), (20, 40))  # shown upright
        self.assertEqual(len(self.files), 2)
        for content in self.files.values():
            self.assertNotIn(b'SECRET', content)
            self.assertFalse(opened(content).getexif())

    def test_bad_uploads_store_nothing(self):
        gif = BytesIO()
        Image.new('P', (5, 5)).save(gif, format='GIF')
        for contents in ([b'<svg onload=alert(1)>'], [gif.getvalue()], [picture()[:200]], [picture(), b'%PDF-1.4'], [picture()] * 6, [b'']):
            answer = self.send_images(self.a, self.thread, *contents)
            self.assertEqual(answer.status_code, 400, contents[0][:20])
        with patch.dict(images.MAX_PIXELS, JPEG=100):
            self.assertEqual(self.send_images(self.a, self.thread, picture()).status_code, 400)
        with patch.object(images, 'MAX_BYTES', 50):
            self.assertEqual(self.send_images(self.a, self.thread, picture()).status_code, 400)
        self.assertEqual(self.send_images(self.a, self.thread, body='').status_code, 400)
        self.assertEqual(self.send_images(self.a, self.thread, picture(), senderId='2').status_code, 400)
        self.assertEqual(self.send_images(self.a, self.thread, picture(), replyTo='99999').status_code, 400)
        self.assertEqual(self.send_images(self.c, self.thread, picture()).status_code, 403)
        self.assertEqual((self.files, Message.objects.count(), Attachment.objects.count()), ({}, 0, 0))

    def test_storage_failure_sends_nothing_and_can_be_retried(self):
        reference, save, calls = str(uuid.uuid4()), images._save, []

        def failing(name, content):
            calls.append(name)
            if len(calls) == 4:
                raise OSError('down')
            save(name, content)
        with patch.object(images, '_save', failing), patch.object(images, '_remove', lambda name: self.files.pop(name, None)):
            self.assertEqual(self.send_images(self.a, self.thread, picture(), picture(), client_id=reference).status_code, 503)
        self.assertEqual((self.files, Message.objects.count()), ({}, 0))
        self.assertEqual(self.send_images(self.a, self.thread, picture(), client_id=reference).status_code, 201)

    def test_retry_sends_once(self):
        reference = str(uuid.uuid4())
        first = self.send_images(self.a, self.thread, picture(), client_id=reference)
        again = self.send_images(self.a, self.thread, picture(), client_id=reference)
        self.assertEqual((first.status_code, again.status_code, first.json()), (201, 200, again.json()))
        self.assertEqual(self.send_images(self.a, self.thread, picture(colour='blue'), client_id=reference).status_code, 409)
        self.assertEqual(self.say(self.a, self.thread, 'Text', reference).status_code, 409)
        self.assertEqual((len(self.files), Message.objects.count()), (2, 1))

    def test_blocked_and_too_fast_store_nothing(self):
        private = self.open(self.a, kind='peer', recipientId='2')
        self.post(self.b, 'blocks/', {'recipientId': '1'})
        self.assertEqual(self.send_images(self.a, private, picture()).status_code, 403)
        for _ in range(30):
            self.say(self.a, self.thread)
        self.assertEqual(self.send_images(self.a, self.thread, picture()).status_code, 429)
        self.assertEqual(self.files, {})

    def test_deleted_picture_is_hidden_but_the_reviewer_sees_it(self):
        message = self.send_images(self.a, self.thread, picture()).json()
        image_id = message['images'][0]['id']
        removed = self.clients[self.a.pk].delete(f'{chat.BASE}messages/{message["id"]}/', headers={'X-Requested-With': 'XMLHttpRequest'})
        self.assertEqual((removed.status_code, removed.json()['images']), (200, []))
        self.assertEqual(self.listed(self.b)[self.thread]['lastMessage']['imageCount'], 0)
        for account in (self.a, self.b):
            self.assertEqual(self.image(account, image_id).status_code, 403)
        report = self.post(self.b, f'messages/{message["id"]}/report/', {'reason': 'safety'}).json()['id']
        self.assertEqual(self.get(self.reviewer, 'reports/').json()['reports'][0]['message']['images'], message['images'])
        seen = self.get(self.reviewer, f'reports/{report}/images/{image_id}/')
        self.assertEqual((seen.status_code, seen['Cache-Control']), (200, 'private, no-store'))
        self.assertEqual(self.get(self.b, f'reports/{report}/images/{image_id}/').status_code, 403)
        other = self.send_images(self.a, self.thread, picture()).json()['images'][0]['id']  # not reported
        self.assertEqual(self.get(self.reviewer, f'reports/{report}/images/{other}/').status_code, 404)
