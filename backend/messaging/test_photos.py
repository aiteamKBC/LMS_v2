"""Photos of people and groups. Kept in memory here, not in the LMS file storage.

Needs PostgreSQL: python -m messaging.run_postgres_tests messaging.test_photos
"""
import unittest
import uuid
from unittest.mock import patch

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile

from . import images, photos
from . import test_messaging as chat
from .models import Photo
from .test_images import opened, picture


@unittest.skipUnless(getattr(settings, 'MESSAGING_TEST_ISOLATED', False), 'Run messaging.run_postgres_tests')
class PhotoTests(chat.People):
    def setUp(self):
        super().setUp()
        self.group('G1', 'Group A')
        self.group('G2', 'Group B')
        self.tutor, self.other_tutor = self.coach(900), self.coach(901)
        self.a, self.b = self.learner(1, 'G1'), self.learner(2, 'G1')
        self.c = self.learner(3, 'G2', coach='coach901@example.test')

    def put(self, account, path='photo/', content=None, **data):
        return self.clients[account.pk].post(chat.BASE + path, {**data, 'photo': SimpleUploadedFile('me.jpg', content or picture())},
                                             headers={'X-Requested-With': 'XMLHttpRequest'})

    def drop(self, account, path='photo/'):
        return self.clients[account.pk].delete(chat.BASE + path, headers={'X-Requested-With': 'XMLHttpRequest'})

    def seen(self, account, photo):
        return self.get(account, f'photos/{photo}/').status_code

    def test_group_and_coach_see_a_learners_photo(self):
        photo = self.put(self.a).json()['photo']
        self.assertEqual([self.seen(account, photo) for account in (self.a, self.b, self.tutor, self.c, self.other_tutor)], [200, 200, 200, 403, 403])
        shown = self.get(self.b, f'photos/{photo}/')
        self.assertEqual((shown['Content-Type'], shown['Cache-Control'], opened(shown.content).size),
                         ('image/jpeg', 'private, max-age=86400, immutable', (512, 512)))
        self.assertEqual(self.get(self.a, 'directory/').json()['me'], {'name': 'Learner 1', 'photo': photo})
        for account in (self.b, self.tutor):
            people = {row['id']: row['photo'] for row in self.get(account, 'directory/').json()['people']}
            self.assertEqual(people['1'], photo)
        self.assertEqual([row['photo'] for row in self.get(self.b, 'members/').json()['members']], [None, photo, None])
        thread = self.open(self.a, kind='group')
        self.assertEqual(self.say(self.a, thread).json()['senderPhoto'], photo)
        self.assertEqual(self.get(self.b, f'threads/{thread}/messages/').json()['messages'][0]['senderPhoto'], photo)
        chat.move(1, group_id='G2', coach_email='coach901@example.test')
        self.assertEqual([self.seen(account, photo) for account in (self.b, self.tutor, self.c, self.other_tutor)], [403, 403, 200, 200])

    def test_learners_see_their_coachs_photo(self):
        photo = self.put(self.tutor).json()['photo']
        self.assertEqual(self.get(self.a, 'directory/').json()['coach']['photo'], photo)
        self.assertEqual([self.seen(account, photo) for account in (self.a, self.c)], [200, 403])

    def test_replacing_and_removing_leave_nothing_behind(self):
        first = self.put(self.a).json()['photo']
        second = self.put(self.a, content=picture(colour='blue')).json()['photo']
        self.assertNotEqual(first, second)
        self.assertEqual((list(self.files), self.seen(self.a, first), self.seen(self.a, second)), ([f'photos/{second}.jpg'], 403, 200))
        for _ in range(2):
            self.assertEqual((self.drop(self.a).status_code, self.files, Photo.objects.count()), (200, {}, 0))
        self.assertIsNone(self.get(self.b, 'directory/').json()['people'][0]['photo'])

    def test_only_the_groups_coach_changes_its_photo(self):
        path = 'members/photo/?groupId=G1'
        for account in (self.a, self.c, self.other_tutor):
            self.assertEqual((self.put(account, path).status_code, self.drop(account, path).status_code), (403, 403))
        photo = self.put(self.tutor, path).json()['photo']
        self.assertEqual(self.get(self.a, 'directory/').json()['groups'][0]['photo'], photo)
        self.assertEqual([self.seen(account, photo) for account in (self.a, self.tutor, self.c, self.other_tutor)], [200, 200, 403, 403])
        self.assertEqual((self.drop(self.tutor, path).status_code, self.files), (200, {}))

    def test_bad_uploads_and_failures_keep_the_photo_there_was(self):
        photo = self.put(self.a).json()['photo']
        for answer in (self.put(self.a, content=b'not a picture'), self.put(self.a, accountId='2'), self.post(self.a, 'photo/', {})):
            self.assertEqual(answer.status_code, 400)
        with patch.object(images, '_save', side_effect=OSError('down')):
            self.assertEqual(self.put(self.a).status_code, 503)
        with patch.object(photos, 'CHANGES_PER_HOUR', 1):
            self.assertEqual(self.put(self.a).status_code, 429)
        self.assertEqual((list(self.files), self.seen(self.b, photo), self.seen(self.b, uuid.uuid4())), ([f'photos/{photo}.jpg'], 200, 403))
