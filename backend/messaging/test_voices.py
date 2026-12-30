"""Voice messages, converted for real. Files are kept in memory here, not in the LMS file storage.

Needs PostgreSQL: python -m messaging.run_postgres_tests messaging.test_voices
"""
import functools
import subprocess
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import imageio_ffmpeg
from django.conf import settings
from django.test import override_settings

from . import images, voices
from . import test_messaging as chat
from .models import Message


@functools.cache
def recording(kind='webm', codec='libopus', seconds=2, tone=440, source='sine', extra=()):
    """What a browser or phone would upload."""
    with tempfile.TemporaryDirectory() as folder:
        target = Path(folder, f'voice.{kind}')
        subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), '-v', 'error', '-f', 'lavfi', '-i', f'{source}=frequency={tone}:duration={seconds}',
                        '-c:a', codec, *extra, str(target)], check=True, capture_output=True)
        return target.read_bytes()


@unittest.skipUnless(getattr(settings, 'MESSAGING_TEST_ISOLATED', False), 'Run messaging.run_postgres_tests')
class VoiceTests(chat.People):
    def setUp(self):
        super().setUp()
        self.group('G1', 'Group A')
        self.group('G2', 'Group B')
        self.tutor, self.reviewer = self.coach(900), self.coach(800, access='enrolment')
        self.enterContext(override_settings(MESSAGING_REPORT_REVIEWERS={'login800@example.test'}))
        self.a, self.b, self.c = self.learner(1, 'G1'), self.learner(2, 'G1'), self.learner(3, 'G2')
        self.thread = self.open(self.a, kind='group')

    def voice(self, account, message):
        return self.get(account, f'messages/{message}/voice/')

    def test_every_recorder_format_becomes_one_that_members_can_play(self):
        for kind, codec in (('webm', 'libopus'), ('ogg', 'libopus'), ('m4a', 'aac')):
            answer = self.send_voice(self.a, self.thread, recording(kind, codec))
            self.assertEqual((answer.status_code, answer.json().get('voice'), answer.json().get('body')), (201, {'seconds': 2}, ''), kind)
        sent = answer.json()
        self.assertEqual(self.get(self.b, f'threads/{self.thread}/messages/').json()['messages'][-1]['voice'], {'seconds': 2})
        self.assertEqual(self.listed(self.b)[self.thread]['lastMessage']['voice'], {'seconds': 2})
        for account in (self.a, self.b, self.tutor):
            heard = self.voice(account, sent['id'])
            self.assertEqual((heard.status_code, heard['Content-Type'], heard['X-Content-Type-Options'], heard['Cache-Control']),
                             (200, 'audio/mp4', 'nosniff', 'private, max-age=86400, immutable'))
        self.assertEqual(heard.content[4:8], b'ftyp')
        text = self.say(self.b, self.thread, 'Heard it', replyTo=sent['id']).json()
        self.assertEqual((text['replyTo']['voice'], text['voice']), ({'seconds': 2}, None))
        self.assertEqual(self.voice(self.c, sent['id']).status_code, 403)
        self.assertEqual(self.voice(self.b, text['id']).status_code, 403)
        chat.move(2, group_id='G2')
        self.assertEqual(self.voice(self.b, sent['id']).status_code, 403)

    def test_nothing_but_the_sound_is_kept(self):
        hidden = recording('m4a', 'aac', extra=('-metadata', 'comment=SECRET-NOTE')) + b'SECRET-NOTE'
        self.assertIn(b'SECRET-NOTE', hidden[:-11])
        self.assertEqual(self.send_voice(self.a, self.thread, hidden).status_code, 201)
        self.assertNotIn(b'SECRET', *self.files.values())

    def test_bad_uploads_store_nothing(self):
        listing = b"ffconcat version 1.0\nfile 'C:/Windows/win.ini'\n"
        for content in (b'', b'not audio', b'%PDF-1.4', listing, b'#EXTM3U\n#EXTINF:1,\nhttp://127.0.0.1/x.ts\n', recording()[:60], recording('wav', 'pcm_s16le')):
            self.assertEqual(self.send_voice(self.a, self.thread, content).status_code, 400, content[:20])
        with patch.object(voices, 'MAX_SECONDS', 1), patch.object(voices, 'GRACE_SECONDS', 0):
            self.assertIn('minutes long', self.send_voice(self.a, self.thread, recording()).json()['error'])
        with patch.object(voices, 'MAX_BYTES', 50):
            self.assertEqual(self.send_voice(self.a, self.thread, recording()).status_code, 400)
        for extra in ({'body': 'Text too'}, {'senderId': '2'}, {'replyTo': '99999'}):
            self.assertEqual(self.send_voice(self.a, self.thread, recording(), **extra).status_code, 400, extra)
        self.assertEqual(self.send_voice(self.c, self.thread, recording()).status_code, 403)
        self.assertEqual((self.files, Message.objects.count()), ({}, 0))

    def test_retry_sends_once(self):
        reference = str(uuid.uuid4())
        with patch.object(images, '_save', side_effect=OSError('down')):
            self.assertEqual(self.send_voice(self.a, self.thread, recording(), reference).status_code, 503)
        first, again = (self.send_voice(self.a, self.thread, recording(), reference) for _ in range(2))
        self.assertEqual((first.status_code, again.status_code, first.json()), (201, 200, again.json()))
        self.assertEqual(self.send_voice(self.a, self.thread, recording(tone=600), reference).status_code, 409)
        self.assertEqual(self.say(self.a, self.thread, 'Text', reference).status_code, 409)
        self.assertEqual((len(self.files), Message.objects.count()), (1, 1))

    def test_blocked_stores_nothing(self):
        private = self.open(self.a, kind='peer', recipientId='2')
        self.post(self.b, 'blocks/', {'recipientId': '1'})
        self.assertEqual((self.send_voice(self.a, private, recording()).status_code, self.files), (403, {}))

    def test_deleted_voice_is_hidden_but_the_reviewer_hears_it(self):
        message = self.send_voice(self.a, self.thread, recording()).json()['id']
        self.assertIsNone(self.delete(self.a, message).json()['voice'])
        self.assertIsNone(self.listed(self.b)[self.thread]['lastMessage']['voice'])
        for account in (self.a, self.b):
            self.assertEqual(self.voice(account, message).status_code, 403)
        report = self.post(self.b, f'messages/{message}/report/', {'reason': 'safety'}).json()['id']
        self.assertEqual(self.get(self.reviewer, 'reports/').json()['reports'][0]['message']['voice'], {'seconds': 2})
        heard = self.get(self.reviewer, f'reports/{report}/voice/')
        self.assertEqual((heard.status_code, heard['Cache-Control']), (200, 'private, no-store'))
        self.assertEqual(self.get(self.b, f'reports/{report}/voice/').status_code, 403)
        text = self.say(self.a, self.thread).json()['id']
        other = self.post(self.b, f'messages/{text}/report/', {'reason': 'safety'}).json()['id']
        self.assertEqual(self.get(self.reviewer, f'reports/{other}/voice/').status_code, 404)
