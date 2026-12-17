"""Public QR tests for the isolated Engagement runners."""

import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from django.conf import settings
from django.db import ProgrammingError, connection
from django.test import RequestFactory

from learner_api.models import Employer, EnrolmentUser, LearnerProfile, PlacementProgramme
from login.api_gate import rule_for
from login.models import LoginAccount
from . import feedback, qr_feedback
from .models import FeedbackForm, FeedbackQrPublication, FeedbackQrResponse, FeedbackQuestion, FeedbackResponse, FeedbackSection


class FeedbackQrTests(TestCase):
    def setUp(self):
        self.assertTrue((connection.vendor == 'sqlite' and connection.settings_dict['NAME'] == ':memory:')
                        or (getattr(settings, 'ATTENDEE_TEST_ISOLATED', False)
                            and connection.settings_dict['HOST'] == '127.0.0.1'
                            and connection.settings_dict['NAME'].startswith('lms_attendee_')))
        FeedbackQrPublication.objects.all().delete()
        FeedbackQrResponse.objects.all().delete()
        PlacementProgramme.objects.get_or_create(pk='merge-fixture-programme', defaults={'name': 'Synthetic programme'})
        self.factory = RequestFactory()
        self.actor = SimpleNamespace(role='staff')
        auth = patch('engagement_api.permissions.authenticate_request', side_effect=lambda _: self.actor)
        auth.start()
        self.addCleanup(auth.stop)
        self.form, self.question = self.template('Public module form')

    def template(self, title, *, status='published', form_type='end_module'):
        form = FeedbackForm.objects.create(title=title, form_type=form_type, status=status, created_by='Test')
        section = FeedbackSection.objects.create(form=form, title='Questions')
        question = FeedbackQuestion.objects.create(section=section, question_type='long_text', required=True,
                                                   question_text='What worked well?', config={'analytics': {'importance': 'high'}})
        return form, question

    def publish(self, form=None, enabled=True):
        request = self.factory.patch('/settings/', {'enabled': enabled}, content_type='application/json')
        request._dont_enforce_csrf_checks = True
        return qr_feedback.publication(request, (form or self.form).pk)

    def post(self, action='open', check_csrf=False, **fields):
        body = {'action': action, 'formType': 'end_module', 'email': 'visitor@example.test', **fields}
        request = self.factory.post('/engagement_api/feedback/public-qr/', body, content_type='application/json')
        request._dont_enforce_csrf_checks = not check_csrf
        return qr_feedback.access(request)

    def test_only_explicit_public_form_is_available_and_has_no_account_data(self):
        self.assertEqual(self.post().status_code, 404)
        self.assertEqual(self.publish().status_code, 200)
        self.template('Newer private template')
        saved = FeedbackResponse.objects.create(learner_id='12', learner_name='Private respondent', form=self.form)
        self.actor = None
        with patch('login.sessions.authenticate_request', side_effect=AssertionError('Public QR must not inspect a login')):
            response = self.post(learnerId='12', responseId=saved.pk)
        self.assertEqual(response.status_code, 200)
        layout = json.loads(response.content)['form']
        self.assertEqual(set(layout), {'title', 'description', 'instructions', 'sections'})
        self.assertEqual(layout['title'], 'Public module form')
        self.assertNotIn('analytics', layout['sections'][0]['questions'][0]['config'])
        self.assertEqual(self.post(formType='general').status_code, 404)
        self.assertEqual(feedback.responses_collection(self.factory.get('/responses/', {'includeQrResponses': '1'})).status_code, 401)
        self.assertEqual(FeedbackResponse.objects.get(pk=saved.pk).learner_name, 'Private respondent')

    def test_writes_only_a_new_public_response_and_retries_do_not_change_it(self):
        self.publish()
        token = json.loads(self.post().content)['token']
        private = FeedbackResponse.objects.create(form=self.form, learner_id='12', learner_name='Private respondent')
        self.assertEqual(self.post('submit', token=token, answers={}).status_code, 400)
        self.assertEqual(self.post('submit', token=token, answers={'99999': 'Other question'}).status_code, 400)
        self.assertEqual(self.post('submit', token=token, email='other@example.test', answers={}).status_code, 400)
        self.assertEqual(self.post('submit', token=token + 'tampered', answers={}).status_code, 400)
        answers = {str(self.question.pk): 'Good examples'}
        self.assertEqual(self.post('submit', token=token, responseId=private.pk, learnerId='12', answers=answers).status_code, 201)
        self.assertEqual(self.post('submit', token=token, answers={str(self.question.pk): 'Do not replace'}).status_code, 200)
        saved = FeedbackQrResponse.objects.get()
        self.assertEqual(saved.email, 'visitor@example.test')
        self.assertEqual(saved.answers, answers)
        self.assertEqual(FeedbackResponse.objects.filter(form=self.form).count(), 1)
        self.actor = SimpleNamespace(role='learner')
        self.assertEqual(qr_feedback.response_detail(self.factory.get('/responses/'), saved.pk).status_code, 403)
        self.actor = SimpleNamespace(role='admin')
        self.assertEqual(json.loads(qr_feedback.response_detail(self.factory.get('/responses/'), saved.pk).content)['response']['answers'], answers)

        regular = json.loads(feedback.responses_collection(self.factory.get('/responses/')).content)
        self.assertEqual([row['id'] for row in regular['responses'] if row['formId'] == self.form.pk], [private.pk])
        self.assertNotIn('qrResponses', regular)
        common = json.loads(feedback.responses_collection(self.factory.get('/responses/', {'includeQrResponses': '1', 'formId': self.form.pk})).content)
        self.assertEqual([row['id'] for row in common['responses']], [private.pk])
        self.assertEqual(common['qrResponses'][0]['id'], str(saved.pk))
        self.assertEqual(common['qrResponses'][0]['formId'], self.form.pk)
        self.assertEqual(common['qrResponses'][0]['templateKey'], str(self.form.template_key))
        self.assertNotIn('answers', common['qrResponses'][0])
        self.assertEqual(qr_feedback.response_summaries(status='in_progress'), [])
        newer = FeedbackForm.objects.create(title='Next version', form_type=self.form.form_type,
            template_key=self.form.template_key, version=self.form.version + 1, is_current=False, created_by='Synthetic')
        scoped = json.loads(feedback.responses_collection(self.factory.get('/responses/', {
            'formId': newer.pk, 'includeVersions': '1', 'includeQrResponses': '1',
        })).content)
        self.assertEqual([item['id'] for item in scoped['qrResponses']], [str(saved.pk)])
        self.assertEqual([item['id'] for item in scoped['responses']], [private.pk])

    def test_replacement_changes_which_form_opens_and_invalidates_unsubmitted_tokens(self):
        self.publish()
        original = json.loads(self.post().content)
        replacement, _ = self.template('Other public module form')
        self.assertEqual(self.publish(replacement).status_code, 200)
        self.assertEqual(self.post('submit', token=original['token'], answers={str(self.question.pk): 'Old form'}).status_code, 409)
        self.assertEqual(json.loads(self.post().content)['form']['title'], replacement.title)
        self.publish(self.form, enabled=False)
        self.assertEqual(self.post().status_code, 200)
        self.publish(replacement, enabled=False)
        self.assertEqual(self.post().status_code, 404)

    def test_staff_gets_the_name_linked_to_the_entered_email_but_visitors_do_not(self):
        learner, = EnrolmentUser.all_learners.bulk_create([
            EnrolmentUser(programme_id='merge-fixture-programme', username='Example Module Learner', email='module@example.test', learner_type='commercial'),
        ])
        LearnerProfile.objects.bulk_create([
            LearnerProfile(full_name='Example Module Learner', email='alias@example.test', enrolment_id=learner.pk, lifecycle_status='active'),
        ])
        LoginAccount.objects.bulk_create([
            LoginAccount(subject_type='learner', subject_id=learner.pk, role='learner', email='login@example.test', display_name='Example Module Learner'),
        ])
        self.publish()
        for email in (' MODULE@example.test ', 'alias@example.test', 'login@example.test'):
            body = json.loads(self.post(email=email).content)
            self.assertEqual(set(body), {'form', 'token'})
            self.assertNotIn('Example Module Learner', json.dumps(body))
            result = self.post('submit', email=email, token=body['token'], answers={str(self.question.pk): 'Good'})
            self.assertEqual(result.status_code, 201)
        self.assertEqual({row['respondentName'] for row in qr_feedback.response_summaries()}, {'Example Module Learner'})
        saved = FeedbackQrResponse.objects.get(email='alias@example.test')
        details = qr_feedback.response_detail(self.factory.get('/responses/'), saved.pk)
        self.assertEqual(json.loads(details.content)['response']['respondentName'], 'Example Module Learner')

    def test_staff_names_skip_ambiguous_emails_and_lookup_employers_for_employer_forms(self):
        learner, = EnrolmentUser.all_learners.bulk_create([EnrolmentUser(programme_id='merge-fixture-programme', username='First learner', email='shared@example.test')])
        LoginAccount.objects.bulk_create([
            LoginAccount(subject_type='learner', subject_id=learner.pk + 1, role='learner', email='shared@example.test', display_name='Another learner'),
        ])
        Employer.objects.create(first_name='Example', surname='Employer', email='shared@example.test')
        for form_type, email in [('end_module', 'shared@example.test'), ('end_module', 'unknown@example.test'),
                                  ('post_progress_review_employer', 'shared@example.test')]:
            FeedbackQrResponse.objects.create(pk=uuid4(), form_type=form_type, email=email, layout={'title': 'Example'}, answers={})
        rows = {(row['formType'], row['email']): row['respondentName'] for row in qr_feedback.response_summaries()}
        self.assertEqual(rows, {('end_module', 'shared@example.test'): None, ('end_module', 'unknown@example.test'): None,
                                ('post_progress_review_employer', 'shared@example.test'): 'Example Employer'})

    def test_requires_staff_to_publish_and_keeps_unpublished_and_photo_forms_private(self):
        draft, _ = self.template('Draft', status='draft')
        self.assertEqual(self.publish(draft).status_code, 409)
        self.question.question_type = 'photo_upload'
        self.question.save(update_fields=['question_type'])
        self.assertEqual(self.publish().status_code, 400)
        self.actor = SimpleNamespace(role='learner')
        self.assertEqual(self.publish().status_code, 403)
        self.assertEqual(self.post().status_code, 404)

    def test_public_access_preserves_csrf_and_existing_api_gates(self):
        self.publish()
        self.assertEqual(self.post(check_csrf=True).status_code, 403)
        request = self.factory.get('/engagement_api/feedback/public-qr/csrf/')
        token = json.loads(qr_feedback.csrf(request).content)['csrfToken']
        post = self.factory.post('/engagement_api/feedback/public-qr/',
                                 {'action': 'open', 'formType': 'end_module', 'email': 'visitor@example.test'},
                                 content_type='application/json', HTTP_X_CSRFTOKEN=token)
        post.COOKIES[settings.CSRF_COOKIE_NAME] = request.META['CSRF_COOKIE']
        self.assertEqual(qr_feedback.access(post).status_code, 200)
        self.assertIsNone(rule_for('/engagement_api/feedback/public-qr/'))
        for path in ('/engagement_api/feedback/qr-responses/', '/engagement_api/feedback/my-forms/',
                     '/engagement_api/feedback/forms/2/qr-publication/'):
            self.assertIsNotNone(rule_for(path))

    def test_missing_qr_storage_returns_json_and_preserves_regular_responses(self):
        class UndefinedTable(Exception):
            sqlstate = '42P01'

        def missing(table):
            error = ProgrammingError('Relation missing')
            error.__cause__ = UndefinedTable(f'relation "Feedback".{table} does not exist')
            return error

        with patch.object(FeedbackQrPublication.objects, 'select_related',
                          side_effect=missing('feedback_qr_publications')):
            response = self.post()
        self.assertEqual(response.status_code, 503)
        self.assertEqual(json.loads(response.content), {'error': qr_feedback.TEMPORARILY_UNAVAILABLE})

        response = FeedbackResponse.objects.create(form=self.form, learner_id='12', learner_name='Example respondent')
        request = self.factory.get('/responses/', {'includeQrResponses': '1', 'formId': self.form.pk})
        with patch.object(qr_feedback, 'response_summaries', side_effect=missing('feedback_qr_responses')):
            result = feedback.responses_collection(request)
        data = json.loads(result.content)
        self.assertEqual(result.status_code, 200)
        self.assertEqual([row['id'] for row in data['responses']], [response.pk])
        self.assertIn('temporarily unavailable', data['qrResponsesError'])
        self.assertNotIn('qrResponses', data)
