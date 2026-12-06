"""Actual feedback persistence in the network-denied, in-memory runner."""
from datetime import timedelta
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid

from django.apps import apps
from django.core import signing
from django.db import connection
from django.test import Client, RequestFactory
from django.urls import reverse
from django.utils import timezone

from login.api_gate import rule_for
from . import feedback, lecture_public_feedback as public, lecture_recipient_links as links
from .models import (FeedbackAnswer, FeedbackDelivery, FeedbackDeliveryQuestion,
                     FeedbackDeliveryRecipient, FeedbackForm, FeedbackQuestion,
                     FeedbackResponse, FeedbackSection, FeedbackUpload)


class LectureRecipientLinkTests(unittest.TestCase):
    def setUp(self):
        assert connection.vendor == 'sqlite' and connection.settings_dict['NAME'] == ':memory:'
        with connection.cursor() as cursor:
            for model in reversed(list(apps.get_app_config('engagement_api').get_models())):
                cursor.execute(f'DELETE FROM {connection.ops.quote_name(model._meta.db_table)}')
        self.factory = RequestFactory()
        self.actor = SimpleNamespace(role='staff')
        for target, kwargs in [
            ('engagement_api.permissions.authenticate_request', {'side_effect': lambda _: self.actor}),
            ('engagement_api.quality_ticket_automation.process_response', {}),
        ]:
            patcher = patch(target, **kwargs)
            patcher.start(); self.addCleanup(patcher.stop)
        now = timezone.now()
        self.form = FeedbackForm.objects.create(title='Live Sessions Feedback', form_type='post_lecture',
                                                status='published', created_by='Synthetic reviewer')
        FeedbackForm.objects.filter(pk=self.form.pk).update(created_at=now - timedelta(days=3))
        self.form.refresh_from_db()
        section = FeedbackSection.objects.create(form=self.form, title='Teaching')
        self.question = FeedbackQuestion.objects.create(section=section, question_type='rating',
            question_text='How clear were the explanations?', required=True)
        self.unselected = FeedbackQuestion.objects.create(section=section, question_type='long_text',
            question_text='A question from a different draw', required=True)
        self.delivery = FeedbackDelivery.objects.create(form=self.form, occurrence_key='synthetic-occurrence-a',
            module_catalogue_id='synthetic-module', session_title='Synthetic Risk Session 11',
            starts_at=now-timedelta(hours=3), ends_at=now-timedelta(hours=1),
            available_at=now-timedelta(hours=1), question_set_pinned=True)
        self.other_delivery = FeedbackDelivery.objects.create(form=self.form, occurrence_key='synthetic-occurrence-b',
            module_catalogue_id='other-module', session_title='Another lecture',
            starts_at=now-timedelta(hours=2), available_at=now-timedelta(hours=1))
        FeedbackDeliveryQuestion.objects.create(delivery=self.delivery, question=self.question)
        self.recipient = FeedbackDeliveryRecipient.objects.create(delivery=self.delivery, learner_id='11',
            learner_name='Synthetic Learner A')
        self.other_recipient = FeedbackDeliveryRecipient.objects.create(delivery=self.delivery, learner_id='12',
            learner_name='Synthetic Learner B')
        self.learners = {
            '11': SimpleNamespace(pk=11, username='Synthetic Learner A', email='a@example.test', programme='Synthetic', learner_type='apprenticeship'),
            '12': SimpleNamespace(pk=12, username='Synthetic Learner B', email='b@example.test', programme='Synthetic', learner_type='commercial'),
        }
        patcher = patch.object(public.EnrolmentUser.all_learners, 'filter', side_effect=lambda **kw:
            SimpleNamespace(first=lambda: self.learners.get(str(kw.get('pk')))))
        patcher.start(); self.addCleanup(patcher.stop)
        patcher = patch.object(feedback.EnrolmentUser.all_learners, 'get', side_effect=lambda **kw:
            self.learners[str(kw['pk'])])
        patcher.start(); self.addCleanup(patcher.stop)
        self.token = links.recipient_link_token(self.recipient)

    def request(self, action='read', token=None, **data):
        return self.factory.post('/engagement_api/feedback/public-lecture/', json.dumps({
            'action': action, 'token': self.token if token is None else token, **data,
        }), content_type='application/json')

    def read(self, token=None):
        return public.public_lecture_access(self.request(token=token))

    def test_personal_link_reads_exact_lecture_without_email_or_login(self):
        response = self.read()
        self.assertEqual(response.status_code, 200, response.content)
        data = json.loads(response.content)
        self.assertEqual(data['learner']['name'], 'Synthetic Learner A')
        self.assertEqual(data['lecture']['title'], self.delivery.session_title)
        self.assertEqual([q['id'] for s in data['form']['sections'] for q in s['questions']], [self.question.id])
        self.assertEqual(response['Cache-Control'], 'private, no-store')
        self.assertEqual(FeedbackResponse.objects.count(), 0)

    def test_each_learner_type_saves_only_its_own_response(self):
        for recipient in (self.recipient, self.other_recipient):
            with self.subTest(learner_id=recipient.learner_id):
                token = links.recipient_link_token(recipient)
                response = public.public_lecture_access(self.request('save', token=token,
                    learnerId='999', deliveryId=self.other_delivery.pk, email='somebody-else@example.test',
                    answers={str(self.question.pk): 4}, submit=True))
                self.assertEqual(response.status_code, 200, response.content)
                saved = FeedbackResponse.objects.get(pk=json.loads(response.content)['response']['id'])
                self.assertEqual(saved.learner_id, recipient.learner_id)
                self.assertEqual(saved.delivery_id, self.delivery.pk)
        self.assertEqual(FeedbackResponse.objects.count(), 2)
        self.assertFalse(FeedbackResponse.objects.filter(delivery=self.other_delivery).exists())

    def test_saved_progress_and_completed_answer_remain_owned(self):
        result = public.public_lecture_access(self.request('save', answers={str(self.question.pk): 3}, submit=False))
        self.assertEqual(result.status_code, 200)
        self.assertEqual(json.loads(self.read().content)['form']['response']['answers'], {str(self.question.pk): 3})
        other = self.read(links.recipient_link_token(self.other_recipient))
        self.assertEqual(json.loads(other.content)['form']['response']['answers'], {})
        self.assertEqual(public.public_lecture_access(self.request('save', answers={}, submit=True)).status_code, 200)
        self.assertEqual(public.public_lecture_access(self.request('save', answers={str(self.question.pk): 5}, submit=True)).status_code, 409)
        self.assertEqual(FeedbackAnswer.objects.get().answer, 3)

    def test_required_and_pinned_question_validation_is_preserved(self):
        self.assertEqual(public.public_lecture_access(self.request('save', answers={}, submit=True)).status_code, 400)
        self.assertEqual(public.public_lecture_access(self.request('save', answers={str(self.unselected.pk): 'outside draw'}, submit=False)).status_code, 400)
        self.assertEqual(public.public_lecture_access(self.request('save', answers={str(self.question.pk): 9}, submit=True)).status_code, 400)
        self.assertEqual(FeedbackResponse.objects.count(), 0)

    def test_tampered_expired_and_wrong_purpose_tokens_are_rejected(self):
        altered = self.token[:-1] + ('x' if self.token[-1] != 'x' else 'y')
        with patch('django.core.signing.time.time', return_value=0):
            expired = links.recipient_link_token(self.recipient)
        wrong_purpose = links.PREFIX + signing.dumps({'recipient': self.recipient.pk}, salt='unrelated')
        for token in (altered, expired, wrong_purpose, 'personal.invalid', 'personal.' + 'x' * 1025):
            with self.subTest(token_kind=token[:12]):
                self.assertEqual(self.read(token).status_code, 404)
        self.assertEqual(FeedbackResponse.objects.count(), 0)

    def test_reassigning_recipient_invalidates_existing_link(self):
        FeedbackDeliveryRecipient.objects.filter(pk=self.recipient.pk).update(learner_id='12')
        self.assertEqual(self.read().status_code, 404)

    def test_personal_token_cannot_discover_a_different_lecture(self):
        with patch.object(public, '_latest_available_delivery') as latest:
            self.assertEqual(public.public_lecture_access(self.request('discover', email='b@example.test')).status_code, 400)
            latest.assert_not_called()

    def test_qr_claimed_recipient_still_requires_its_active_module(self):
        FeedbackDeliveryRecipient.objects.filter(pk=self.recipient.pk).update(public_claimed_at=timezone.now())
        with patch.object(public, 'assigned_active_module_ids', return_value=set()):
            self.assertEqual(self.read().status_code, 404)
            self.assertEqual(links.issue_recipient_link(self.factory.post('/'), self.delivery.pk, self.recipient.pk).status_code, 404)
        with patch.object(public, 'assigned_active_module_ids', return_value={'synthetic-module'}):
            self.assertEqual(self.read().status_code, 200)

    def test_revoked_recipient_cannot_read_save_or_be_reactivated(self):
        FeedbackDeliveryRecipient.objects.filter(pk=self.recipient.pk).update(revoked_at=timezone.now())
        self.assertEqual(self.read().status_code, 404)
        self.assertEqual(public.public_lecture_access(self.request('save', answers={str(self.question.pk): 4}, submit=True)).status_code, 404)
        self.recipient.refresh_from_db()
        self.assertIsNotNone(self.recipient.revoked_at)
        self.assertEqual(FeedbackResponse.objects.count(), 0)

    def test_closed_draft_future_and_wrong_form_type_are_unavailable(self):
        cases = [(self.delivery, 'status', 'closed'), (self.form, 'status', 'draft'),
                 (self.form, 'form_type', 'general'),
                 (self.delivery, 'available_at', timezone.now()+timedelta(days=1)),
                 (self.form, 'start_date', timezone.now()+timedelta(days=1))]
        for item, field, value in cases:
            original = getattr(item, field)
            with self.subTest(field=field, value=value):
                type(item).objects.filter(pk=item.pk).update(**{field: value})
                self.assertEqual(self.read().status_code, 404)
                type(item).objects.filter(pk=item.pk).update(**{field: original})

    def test_staff_can_issue_a_fragment_link_but_cannot_change_delivery(self):
        for role in ('staff', 'admin'):
            self.actor = SimpleNamespace(role=role)
            response = links.issue_recipient_link(self.factory.post('/'), self.delivery.pk, self.recipient.pk)
            self.assertEqual(response.status_code, 200)
            data = json.loads(response.content)
            self.assertTrue(data['path'].startswith('/lecture-feedback#token=personal.'))
            token = data['path'].split('#token=')[1]
            self.assertEqual(links.recipient_for_token(token).pk, self.recipient.pk)
            self.assertEqual(response['Cache-Control'], 'private, no-store')
        self.assertEqual(links.issue_recipient_link(self.factory.post('/'), self.other_delivery.pk, self.recipient.pk).status_code, 404)
        self.assertEqual(links.issue_recipient_link(self.factory.get('/'), self.delivery.pk, self.recipient.pk).status_code, 405)
        self.assertEqual(FeedbackResponse.objects.count(), 0)

    def test_only_staff_can_issue_links(self):
        for role, expected in [('learner', 403), ('employer', 403), ('coach', 403), (None, 401)]:
            self.actor = SimpleNamespace(role=role) if role else None
            self.assertEqual(links.issue_recipient_link(self.factory.post('/'), self.delivery.pk, self.recipient.pk).status_code, expected)

    def test_existing_qr_flow_still_requires_email_and_module_membership(self):
        qr = public.lecture_token(self.delivery)
        with patch.object(public, '_learner_for_email', return_value=self.learners['11']), \
             patch.object(public, '_eligible_modules', return_value={'synthetic-module': SimpleNamespace(group_id='')}):
            response = public.public_lecture_access(self.request(token=qr, email='a@example.test'))
            self.assertEqual(response.status_code, 200)
        with patch.object(public, '_learner_for_email', return_value=None):
            self.assertEqual(self.read(qr).status_code, 404)

    def test_csrf_and_api_gates_are_preserved(self):
        self.assertIsNone(rule_for('/engagement_api/feedback/public-lecture/'))
        issue_path = reverse('feedback-lecture-recipient-link', args=[self.delivery.pk, self.recipient.pk])
        self.assertIsNotNone(rule_for(issue_path))
        client = Client(enforce_csrf_checks=True, HTTP_HOST='localhost')
        response = client.post('/engagement_api/feedback/public-lecture/',
            json.dumps({'action': 'save', 'token': self.token, 'answers': {}, 'submit': True}), content_type='application/json')
        self.assertEqual(response.status_code, 403)

    def test_photos_are_scoped_to_the_bearer_owner(self):
        other_response = FeedbackResponse.objects.create(form=self.form, delivery=self.delivery, learner_id='12', learner_name='Synthetic B')
        upload = FeedbackUpload.objects.create(id=uuid.uuid4(), response=other_response, question=self.question,
            blob_name='synthetic-private-blob', original_name='synthetic.jpg', size=10, content_type='image/jpeg')
        request = self.factory.get('/', HTTP_X_LECTURE_FEEDBACK_TOKEN=self.token)
        with patch.object(public.evidence_storage, 'download_blob_bytes') as download:
            self.assertEqual(public.public_photo_content(request, upload.id).status_code, 404)
            self.assertEqual(public.public_photo_remove(self.request(uploadId=str(upload.id))).status_code, 404)
            download.assert_not_called()
        self.assertTrue(FeedbackUpload.objects.filter(pk=upload.pk).exists())

    def test_personal_photo_upload_uses_only_the_signed_recipient(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        request = self.factory.post('/', {'token': self.token, 'learnerId': '12',
            'questionId': str(self.question.pk), 'photo': SimpleUploadedFile('synthetic.jpg', b'synthetic')})
        with patch.object(public, 'upload_owned_photo', return_value=public.JsonResponse({'answer': {}})) as upload:
            self.assertEqual(public.public_photo_upload(request).status_code, 200)
            self.assertEqual(upload.call_args.kwargs['learner_id'], '11')
            self.assertEqual(upload.call_args.kwargs['recipient'].pk, self.recipient.pk)

    def test_personal_photo_read_and_remove_preserve_other_responses(self):
        own = FeedbackResponse.objects.create(form=self.form, delivery=self.delivery, learner_id='11', learner_name='Synthetic A')
        upload = FeedbackUpload.objects.create(response=own, question=self.question,
            blob_name='synthetic-own-blob', original_name='synthetic.jpg', size=10)
        FeedbackAnswer.objects.create(response=own, question=self.question, answer={'uploadId': str(upload.pk)})
        with patch.object(public.evidence_storage, 'azure_configured', return_value=True), \
             patch.object(public.evidence_storage, 'download_blob_bytes', return_value=b'synthetic-image') as download, \
             patch.object(public.evidence_storage, 'delete_blob') as delete:
            request = self.factory.get('/', HTTP_X_LECTURE_FEEDBACK_TOKEN=self.token)
            response = public.public_photo_content(request, upload.pk)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.content, b'synthetic-image')
            self.assertEqual(response['Cache-Control'], 'private, no-store')
            self.assertEqual(public.public_photo_remove(self.request(uploadId=str(upload.pk))).status_code, 200)
            self.assertEqual(download.call_count, 1)
            self.assertEqual(delete.call_count, 1)
        self.assertFalse(FeedbackUpload.objects.filter(pk=upload.pk).exists())
        self.assertIsNone(FeedbackAnswer.objects.get(response=own).answer)
