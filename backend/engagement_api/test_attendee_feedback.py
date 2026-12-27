"""Synthetic rosters, actual in-memory persistence, mocked mail and identities."""
from datetime import timedelta
from io import BytesIO
import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from django.apps import apps
from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import RequestFactory
from django.template.loader import render_to_string
from django.utils import timezone
from openpyxl import Workbook

from login import email_azure
from login.models import LoginAccount
from login.email_azure import send_mail as send_mail_transport
from login.security import hash_token
from . import attendee_feedback as api, attendee_emails, event_emails, event_feedback, event_feedback_views as public, event_rsvp, event_rsvp_views, feedback
from .feedback_analytics import question_analytics
from .form_reporting import form_report_counts
from .models import (Event, EventRsvpCampaign, EventRsvpRecipient, FeedbackAnswer, FeedbackEventCampaign, FeedbackEventRecipient,
                     FeedbackForm, FeedbackQuestion, FeedbackResponse, FeedbackSection, FeedbackAttendeeEmailSetting)


class AttendeeFeedbackTests(unittest.TestCase):
    def setUp(self):
        assert ((connection.vendor == 'sqlite' and connection.settings_dict['NAME'] == ':memory:')
                or (getattr(settings, 'ATTENDEE_TEST_ISOLATED', False)
                    and connection.settings_dict['HOST'] == '127.0.0.1'
                    and connection.settings_dict['NAME'].startswith('lms_attendee_')))
        with connection.cursor() as cursor:
            for model in reversed(list(apps.get_app_config('engagement_api').get_models()) + [LoginAccount]):
                cursor.execute(f'DELETE FROM {connection.ops.quote_name(model._meta.db_table)}')
        self.factory = RequestFactory()
        self.actor = SimpleNamespace(role='staff', subject_type='staff', subject_id=9, display_name='Reviewer', email='reviewer@example.test')
        patcher = patch('engagement_api.permissions.authenticate_request', side_effect=lambda _: self.actor)
        patcher.start(); self.addCleanup(patcher.stop)
        mail = patch.object(email_azure, 'send_mail', return_value=(True, 'ok'))
        self.mail = mail.start(); self.addCleanup(mail.stop)
        quality = patch('engagement_api.quality_ticket_automation.process_response')
        quality.start(); self.addCleanup(quality.stop)
        self.form = FeedbackForm.objects.create(title='Workshop feedback', form_type=api.FORM_TYPE,
                                                status='published', created_by='Reviewer')
        section = FeedbackSection.objects.create(form=self.form, title='Your experience')
        self.question = FeedbackQuestion.objects.create(section=section, question_type='long_text', question_text='Your thoughts?', required=True)
        LoginAccount.objects.bulk_create([
            LoginAccount(subject_type='learner', subject_id=11, email=' Learner@Example.test ', role='learner'),
            LoginAccount(subject_type='staff', subject_id=12, email='staff@example.test', role='staff'),
        ])

    def csv(self, text='Name,Email,Organization\nLearner,learner@example.test,College\nGuest,guest@example.test,Partner\n'):
        return SimpleUploadedFile('attendees.csv', text.encode('utf-8'))

    def prepare(self, text=None):
        preview = api.parse_attendees(self.csv() if text is None else self.csv(text))
        api.import_attendees(self.form.id, preview)
        return preview

    def request(self, payload, token=None):
        if token:
            payload = {**payload, 'token': token}
        return self.factory.post('/engagement_api/feedback/public-event/', json.dumps(payload), content_type='application/json')

    def guest(self):
        return self.form.attendee_recipients.get(learner_id='')

    def token(self):
        return self.mail.call_args.kwargs['text_body'].split('#token=')[1].split('\n')[0]

    def test_latest_rsvp_qr_requires_an_active_invitation_and_the_assigned_account(self):
        form = FeedbackForm.objects.create(title='RSVP form', form_type='event_rsvp', status='published', created_by='Reviewer')
        now = timezone.now()

        def invite(title, learner_id, *, age=0, expired=False, sent=True):
            event = Event.objects.create(title=title, description='', date='', time='', location='', type='online')
            campaign = EventRsvpCampaign.objects.create(event=event, form=form, created_by='Reviewer')
            original_token = f'original-{campaign.pk}'
            recipient = EventRsvpRecipient.objects.create(campaign=campaign, recipient_name='Example invitee',
                recipient_email='rsvp@example.test', learner_id=learner_id, token_hash=hash_token(original_token),
                token_expires_at=now + timedelta(days=-1 if expired else 1),
                invite_status='sent' if sent else 'pending', invitation_sent_at=now if sent else None)
            EventRsvpRecipient.objects.filter(pk=recipient.pk).update(created_at=now - timedelta(days=age))
            return recipient, original_token

        invite('Older invitation', '11', age=3)
        recipient, original_token = invite('Latest available invitation', '11', age=2)
        invite('Expired invitation', '11', age=1, expired=True)
        invite('Unconfirmed invitation', '11', sent=False)
        invite('Another learner’s invitation', '13')
        request = self.factory.get('/qr')
        with patch.object(event_rsvp_views, 'authenticate_request', return_value=None):
            self.assertEqual(event_rsvp_views.latest_assigned(request).status_code, 401)
        account = SimpleNamespace(role='learner', subject_type='learner', subject_id=11)
        with patch.object(event_rsvp_views, 'authenticate_request', return_value=account):
            issued = event_rsvp_views.latest_assigned(request)
            token = json.loads(issued.content)['token']
            self.assertEqual(issued['Cache-Control'], 'private, no-store')
            opened = event_rsvp_views.public_access(self.factory.get('/rsvp', {'token': token}))
            self.assertEqual(json.loads(opened.content)['event']['title'], 'Latest available invitation')

        response_request = self.factory.post('/rsvp', json.dumps({'token': token, 'rsvpStatus': 'maybe', 'answers': {}}),
                                             content_type='application/json')
        for unauthorized in (None, SimpleNamespace(role='learner', subject_type='learner', subject_id=13), self.actor):
            with patch.object(event_rsvp_views, 'authenticate_request', return_value=unauthorized):
                self.assertEqual(event_rsvp_views.public_access(response_request).status_code, 404)
        self.assertFalse(FeedbackResponse.objects.filter(rsvp_recipient=recipient).exists())
        with patch.object(event_rsvp_views, 'authenticate_request', return_value=account):
            self.assertEqual(event_rsvp_views.public_access(response_request).status_code, 200)
        recipient.refresh_from_db()
        self.assertEqual(recipient.rsvp_status, 'maybe')
        self.assertEqual(recipient.token_hash, hash_token(original_token))
        with patch.object(event_rsvp_views, 'authenticate_request', return_value=None):
            legacy = event_rsvp_views.public_access(self.factory.get('/rsvp', {'token': original_token}))
            self.assertEqual(legacy.status_code, 200)
        self.mail.assert_not_called()

    def link_question(self):
        self.question.question_type = 'yes_no_link'
        self.question.config = {
            'linkLabel': 'Book an information session', 'linkUrl': 'https://example.com/book',
            'analytics': {'scoring': 'options', 'optionScores': {'yes': 100, 'no': 0}},
        }
        self.question.save()
        return self.question

    def test_link_question_create_read_and_edit_preserve_configuration(self):
        question = self.link_question()
        payload = {'title': 'Next steps', 'formType': 'general', 'sections': [{
            'title': 'Booking', 'questions': [{'type': question.question_type, 'text': question.question_text,
                'required': True, 'helpText': 'Choose either answer', 'config': question.config}],
        }]}
        created = feedback.forms_collection(self.request(payload))
        self.assertEqual(created.status_code, 201, created.content)
        form = json.loads(created.content)['form']
        saved = form['sections'][0]['questions'][0]
        self.assertEqual(saved['config'], question.config)
        self.assertEqual(saved['type'], 'yes_no_link')
        self.assertEqual(feedback.form_detail(self.factory.get('/'), form['id']).status_code, 200)
        saved['config']['linkLabel'] = 'Choose a time'
        updated = feedback.form_detail(self.factory.patch('/', json.dumps({'sections': form['sections']}),
                                      content_type='application/json'), form['id'])
        self.assertEqual(updated.status_code, 200, updated.content)
        updated_question = json.loads(updated.content)['form']['sections'][0]['questions'][0]
        self.assertEqual(FeedbackQuestion.objects.get(pk=updated_question['id']).config, saved['config'])
        self.question.refresh_from_db()
        self.assertEqual(self.question.config['linkLabel'], 'Book an information session')

    def test_link_configuration_validation_rejects_unsafe_and_missing_destinations(self):
        config = self.link_question().config
        for invalid in [{'linkLabel': ''}, {'linkLabel': ' '}, {'linkLabel': 8}, {'linkLabel': 'x' * 256},
                        {'linkUrl': ''}, {'linkUrl': 'javascript:alert(1)'}, {'linkUrl': 'data:text/html,test'},
                        {'linkUrl': '//example.com/book'}, {'linkUrl': 'https://'}, {'linkUrl': 9},
                        {'linkUrl': 'https://example.com/with space'}, {'linkUrl': 'https://example.com/' + 'a' * 2048}]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                feedback._validated_sections([{'title': 'Next', 'questions': [{
                    'type': 'yes_no_link', 'text': 'Book?', 'config': {**config, **invalid},
                }]}])
        for form_type in feedback.FORM_TYPES:
            with self.subTest(form_type=form_type):
                cleaned = feedback._validated_sections([{'title': 'Next', 'questions': [{
                    'type': 'yes_no_link', 'text': 'Book?', 'config': {**config, 'linkLabel': ' Book ', 'linkUrl': ' https://example.com/book '},
                }]}], form_type=form_type, require_scores=True)
                self.assertEqual(cleaned[0]['questions'][0]['config']['linkLabel'], 'Book')
                self.assertEqual(cleaned[0]['questions'][0]['config']['linkUrl'], 'https://example.com/book')

    def test_link_answers_accept_only_yes_no_or_booleans_and_keep_no_required(self):
        question = self.link_question()
        for value in [True, False, 'yes', 'no', None, '']:
            with self.subTest(value=value):
                self.assertTrue(feedback._valid_answer(question, value))
        for value in [0, 1, 2, 'maybe', 'true', {}, ['yes'], {'linkUrl': 'https://example.com'}]:
            with self.subTest(value=value):
                self.assertFalse(feedback._valid_answer(question, value))
        self.assertFalse(feedback._answer_empty(question, False))
        self.assertFalse(feedback._answer_empty(question, 'no'))
        self.assertTrue(feedback._answer_empty(question, None))

    def test_guest_link_answer_save_resume_and_submit_preserve_no(self):
        self.link_question()
        self.prepare(); api.send_pending(self.form.id); token = self.token()
        payload = {'formId': self.form.id, 'answers': {str(self.question.id): 'yes'}, 'submit': False}
        self.assertEqual(public.public_event_access(self.request(payload, token)).status_code, 200)
        data = json.loads(public.public_event_access(self.request({'action': 'read'}, token)).content)
        self.assertEqual(data['forms'][0]['sections'][0]['questions'][0]['config'], self.question.config)
        self.assertEqual(data['forms'][0]['response']['answers'][str(self.question.id)], 'yes')
        payload.update(answers={str(self.question.id): 'no'}, submit=True)
        self.assertEqual(public.public_event_access(self.request(payload, token)).status_code, 200)
        self.assertEqual(FeedbackAnswer.objects.get().answer, 'no')
        self.assertEqual(FeedbackResponse.objects.get().status, 'completed')

    def test_link_answers_for_both_learner_types_keep_validation_and_ownership(self):
        self.link_question(); self.prepare()
        self.actor = SimpleNamespace(role='learner', subject_type='learner', subject_id=11, display_name='Example learner', email='learner@example.test')
        recipient = self.form.attendee_recipients.get(learner_id='11')
        for learner_type in ['commercial', 'apprenticeship']:
            with self.subTest(learner_type=learner_type), patch.object(feedback.EnrolmentUser.all_learners, 'get', return_value=SimpleNamespace(
                    username='Example learner', programme='', learner_type=learner_type)):
                invalid = feedback.learner_response_save(self.request({'answers': {str(self.question.id): 'maybe'}, 'submit': False}),
                    pk=self.form.id, event_recipient_id=recipient.id)
                self.assertEqual(invalid.status_code, 400)
                valid = feedback.learner_response_save(self.request({'answers': {str(self.question.id): False}, 'submit': False}),
                    pk=self.form.id, event_recipient_id=recipient.id)
                self.assertEqual(valid.status_code, 200, valid.content)
                self.assertIs(FeedbackAnswer.objects.get().answer, False)
        self.actor.subject_id = 99
        denied = feedback.learner_response_save(self.request({'answers': {str(self.question.id): 'yes'}, 'submit': True}),
            pk=self.form.id, event_recipient_id=recipient.id)
        self.assertEqual(denied.status_code, 404)

    def test_link_question_scoring_and_distribution_accept_saved_strings_and_booleans(self):
        from .feedback_scoring import answer_score, question_metrics, validate_analytics_settings
        question = self.link_question()
        validate_analytics_settings('yes_no_link', question.config, require_complete=True)
        for value, expected in [('yes', 100), (True, 100), ('no', 0), (False, 0)]:
            self.assertEqual(answer_score('yes_no_link', question.config, value), expected)
        with self.assertRaises(ValueError):
            validate_analytics_settings('yes_no_link', {**question.config, 'analytics': {
                'scoring': 'options', 'optionScores': {'yes': 100}}}, require_complete=True)
        answers = []
        for index, value in enumerate(['yes', True, 'no', False]):
            response = FeedbackResponse.objects.create(form=self.form, learner_id=str(index), status='completed')
            answers.append(FeedbackAnswer.objects.create(response=response, question=question, answer=value))
        metrics = question_metrics(question, set(), answers=answers)
        self.assertEqual(metrics['answeredCount'], 4)
        self.assertEqual(metrics['score'], 50)
        self.assertEqual(metrics['distribution'], [{'label': 'Yes', 'count': 2}, {'label': 'No', 'count': 2}])

    @unittest.skipUnless(connection.vendor == 'postgresql', 'Requires disposable local PostgreSQL runner')
    def test_link_type_migration_and_sql_are_repeatable_and_preserve_existing_answers(self):
        import importlib
        from django.db import IntegrityError, transaction
        response = FeedbackResponse.objects.create(form=self.form, learner_id='11', status='completed')
        answer = FeedbackAnswer.objects.create(response=response, question=self.question, answer='Preserved answer')
        with connection.cursor() as cursor:
            cursor.execute('''ALTER TABLE "Feedback".feedback_questions
                ADD CONSTRAINT legacy_question_types CHECK (question_type <> 'yes_no_link'),
                ADD CONSTRAINT link_config_marker CHECK (question_type <> 'yes_no_link' OR config ? 'linkUrl')''')
        migration = importlib.import_module('engagement_api.migrations.0019_feedback_yes_no_link')
        for _ in range(2):
            with connection.schema_editor() as editor:
                migration.install(None, editor)
        script = Path(__file__).resolve().parents[1] / 'sql/2026-12-01_feedback_yes_no_link.sql'
        for _ in range(2):
            with connection.cursor() as cursor:
                cursor.execute(script.read_text(encoding='utf-8'), params=None)
        self.link_question()
        answer.refresh_from_db()
        self.assertEqual(answer.answer, 'Preserved answer')
        for kind in feedback.QUESTION_TYPES:
            FeedbackQuestion.objects.create(section=self.question.section, question_type=kind, question_text='Synthetic',
                                            config={'linkUrl': 'https://example.com'})
        with self.assertRaises(IntegrityError), transaction.atomic():
            FeedbackQuestion.objects.create(section=self.question.section, question_type='unsupported', question_text='Invalid')
        with self.assertRaises(IntegrityError), transaction.atomic():
            FeedbackQuestion.objects.create(section=self.question.section, question_type='yes_no_link', question_text='Invalid config')
        with connection.cursor() as cursor:
            cursor.execute('ALTER TABLE "Feedback".feedback_questions DROP CONSTRAINT link_config_marker')

    def test_csv_matches_normalized_learner_email_and_keeps_optional_organization(self):
        preview = api.parse_attendees(self.csv())
        self.assertEqual((preview['learnerCount'], preview['guestCount']), (1, 1))
        self.assertEqual(preview['attendees'][0]['organization'], 'College')
        self.assertEqual(preview['attendees'][0]['learnerId'], '11')
        preview = api.parse_attendees(self.csv('Name,Email\nGuest,guest@example.test\n'))
        self.assertEqual(preview['attendees'][0]['organization'], '')

    def test_staff_account_is_a_guest(self):
        preview = api.parse_attendees(self.csv('Name,Email\nStaff,staff@example.test\n'))
        self.assertEqual(preview['guestCount'], 1)

    def test_excel_aliases_and_blank_rows(self):
        workbook = Workbook(); sheet = workbook.active
        sheet.append(['Full Name', 'Email Address', 'Organisation'])
        sheet.append(['Guest', 'GUEST@example.test', None]); sheet.append([None, None, None])
        data = BytesIO(); workbook.save(data); workbook.close()
        preview = api.parse_attendees(SimpleUploadedFile('attendees.xlsx', data.getvalue()))
        self.assertEqual(preview['attendeeCount'], 1)
        self.assertEqual(preview['attendees'][0]['email'], 'guest@example.test')

    def test_oversized_invalid_and_excess_row_files_are_rejected(self):
        with self.assertRaises(ValueError): api.parse_attendees(SimpleUploadedFile('roster.txt', b'Name,Email'))
        with self.assertRaises(ValueError): api.parse_attendees(SimpleUploadedFile('roster.xlsx', b'not excel'))
        with patch.object(api, 'MAX_UPLOAD_BYTES', 1):
            with self.assertRaises(ValueError): api.parse_attendees(self.csv())
        with patch.object(api, 'MAX_ROWS', 1):
            with self.assertRaises(ValueError): api.parse_attendees(self.csv())

    def test_invalid_duplicate_rows_and_headers_are_reported_without_writes(self):
        preview = api.parse_attendees(self.csv('Name,Email\nA,a@example.test\nB,A@example.test\n,invalid\n'))
        self.assertEqual([row['row'] for row in preview['errors']], [3, 4])
        with self.assertRaises(ValueError): api.import_attendees(self.form.id, preview)
        self.assertEqual(FeedbackEventRecipient.objects.count(), 0)
        for content in ['Name\nA\n', 'Name,Email,Email\nA,a@example.test,a@example.test\n', 'Name,Email\n']:
            with self.assertRaises(ValueError): api.parse_attendees(self.csv(content))

    def test_ambiguous_learner_email_blocks_import(self):
        LoginAccount.objects.bulk_create([LoginAccount(subject_type='learner', subject_id=99, email='learner@example.test', role='learner')])
        preview = api.parse_attendees(self.csv())
        self.assertIn('more than one learner', preview['errors'][0]['error'])
        with self.assertRaises(ValueError): api.import_attendees(self.form.id, preview)

    def test_reimport_is_additive_preserves_identity_organization_response_and_sent_link(self):
        self.prepare(); api.send_pending(self.form.id)
        guest = self.guest()
        response = FeedbackResponse.objects.create(form=self.form, event_recipient=guest, learner_name='Guest')
        FeedbackAnswer.objects.create(response=response, question=self.question, answer='Keep my answer')
        before = guest.token_hash
        LoginAccount.objects.bulk_create([LoginAccount(subject_type='learner', subject_id=22, email=guest.attendee_email, role='learner')])
        self.prepare('Name,Email\nRenamed,guest@example.test\n')
        result = api.send_pending(self.form.id); guest.refresh_from_db()
        self.assertEqual((result['sent'], self.mail.call_count), (0, 1))
        self.assertEqual(self.form.attendee_recipients.count(), 2)
        self.assertEqual((guest.token_hash, guest.organization, guest.learner_id), (before, 'Partner', ''))
        self.assertEqual(FeedbackAnswer.objects.get(response=response).answer, 'Keep my answer')

    def test_mail_goes_only_to_guest_and_only_token_hash_is_stored(self):
        self.prepare(); result = api.send_pending(self.form.id)
        self.assertEqual(result, {'sent': 1, 'failed': 0, 'remaining': 0, 'pending': 0})
        self.mail.assert_called_once()
        self.assertEqual(self.mail.call_args.kwargs['to'], 'guest@example.test')
        self.assertEqual(self.guest().token_hash, hash_token(self.token()))
        self.assertNotEqual(self.guest().token_hash, self.token())

    def test_invitation_context_shows_quality_support_without_exposing_credentials(self):
        result = attendee_emails.email_setting(self.factory.get('/'), self.form.id)
        self.assertEqual(result.status_code, 200)
        data = json.loads(result.content)
        self.assertEqual(data['sender'], 'Quality.Support@kentbusinesscollege.com')
        self.assertEqual(data['replyTo'], data['sender'])
        self.assertEqual(set(data), {'sender', 'replyTo', 'setting', 'templates'})
        self.mail.assert_not_called()

    def test_invitation_and_retry_use_the_dedicated_quality_sender_and_configuration(self):
        config = {'tenant_id': 'quality-test-tenant', 'client_id': 'quality-test-client',
                  'client_secret': 'synthetic-only', 'sender': 'Quality.Support@kentbusinesscollege.com', 'enabled': True}
        self.prepare()
        self.mail.return_value = (False, 'graph 429: rate limited')
        with patch('engagement_api.response_emails.quality_mail_config', return_value=config):
            result = api.send_pending(self.form.id)
            self.assertEqual((result['sent'], result['failed']), (0, 1))
            self.mail.return_value = (True, 'ok')
            result = api.send_pending(self.form.id)
            self.assertEqual((result['sent'], result['failed']), (1, 0))
        self.assertEqual(self.mail.call_count, 2)
        for sent in self.mail.call_args_list:
            self.assertEqual(sent.kwargs['sender_mailbox'], 'Quality.Support@kentbusinesscollege.com')
            self.assertEqual(sent.kwargs['reply_to'], 'Quality.Support@kentbusinesscollege.com')
            self.assertEqual(sent.kwargs['sender_name'], 'KBC Quality Support')
            self.assertIs(sent.kwargs['configuration'], config)
            self.assertTrue(sent.kwargs['redact_logs'])
            self.assertEqual(sent.kwargs['to'], 'guest@example.test')

    def test_actual_transport_uses_quality_app_and_graph_mailbox_without_changing_login_mail(self):
        self.prepare()
        self.mail.side_effect = send_mail_transport
        quality_config = {'tenant_id': 'quality-test-tenant', 'client_id': 'quality-test-client',
                          'client_secret': 'synthetic-quality-only', 'sender': 'Quality.Support@kentbusinesscollege.com', 'enabled': True}
        with patch.dict(os.environ, {
            'QUALITY_MAIL_TENANT_ID': quality_config['tenant_id'], 'QUALITY_MAIL_CLIENT_ID': quality_config['client_id'],
            'QUALITY_MAIL_CLIENT_SECRET': quality_config['client_secret'], 'QUALITY_MAIL_ENABLED': 'true',
            'AZURE_MAIL_ENABLED': 'true', 'AZURE_MAIL_TENANT_ID': 'login-test-tenant',
            'AZURE_MAIL_CLIENT_ID': 'login-test-client', 'AZURE_MAIL_CLIENT_SECRET': 'synthetic-login-only',
            'AZURE_MAIL_SENDER': 'login@example.test',
        }), patch.object(email_azure, '_access_token', return_value='synthetic-token') as token, \
                patch.object(email_azure.httpx, 'post', return_value=SimpleNamespace(status_code=202)) as graph:
            self.assertEqual(api.send_pending(self.form.id)['sent'], 1)
            token.assert_called_once_with(configuration=quality_config)
            self.assertTrue(graph.call_args.args[0].endswith('/users/Quality.Support@kentbusinesscollege.com/sendMail'))
            message = graph.call_args.kwargs['json']['message']
            self.assertEqual(message['from']['emailAddress']['address'], quality_config['sender'])
            self.assertEqual(message['replyTo'][0]['emailAddress']['address'], quality_config['sender'])
            self.assertEqual(message['toRecipients'][0]['emailAddress']['address'], 'guest@example.test')
            self.assertTrue(message['attachments'][0]['isInline'])
            self.assertTrue(graph.call_args.kwargs['json']['saveToSentItems'])
            self.assertEqual(email_azure.mail_config()['sender'], 'login@example.test')

    def test_incomplete_quality_credentials_fail_without_using_the_login_app(self):
        self.prepare()
        self.mail.side_effect = send_mail_transport
        with patch.dict(os.environ, {
            'QUALITY_MAIL_TENANT_ID': 'quality-test-tenant', 'QUALITY_MAIL_CLIENT_ID': '',
            'QUALITY_MAIL_CLIENT_SECRET': '', 'QUALITY_MAIL_ENABLED': 'true', 'AZURE_MAIL_ENABLED': 'true',
            'AZURE_MAIL_TENANT_ID': 'login-test-tenant', 'AZURE_MAIL_CLIENT_ID': 'login-test-client',
            'AZURE_MAIL_CLIENT_SECRET': 'synthetic-login-only', 'AZURE_MAIL_SENDER': 'login@example.test',
        }), patch.object(email_azure.httpx, 'post') as graph:
            result = api.send_pending(self.form.id)
            self.assertEqual((result['sent'], result['failed']), (0, 1))
            graph.assert_not_called()
            self.assertEqual(self.guest().invite_status, 'failed')

    def test_invitation_includes_inline_logo_button_and_unchanged_private_link(self):
        self.prepare(); api.send_pending(self.form.id)
        message = self.mail.call_args.kwargs
        self.assertEqual(message['subject'], f'Feedback: {self.form.title}')
        self.assertIn('Online Event Feedback', message['html_body'])
        self.assertIn('Your experience matters.', message['html_body'])
        self.assertIn('expires in 30 days', message['html_body'])
        link = event_feedback.event_feedback_link(self.token())
        self.assertEqual(message['html_body'].count(f'href="{link}"'), 1)
        self.assertEqual(message['html_body'].count(link), 1)
        self.assertNotIn('If the button does not work', message['html_body'])
        self.assertNotIn('/engagement/reports/feedback/', message['html_body'])
        self.assertNotIn('target="_blank"', message['html_body'])
        logo, = message['attachments']
        self.assertTrue(logo['is_inline'])
        self.assertEqual(logo['content_type'], 'image/png')
        self.assertTrue(logo['content'].startswith(b'\x89PNG\r\n\x1a\n'))
        self.assertIn(f'cid:{logo["content_id"]}', message['html_body'])
        self.assertNotIn('src="https://', message['html_body'])
        self.assertTrue(message['save_to_sent'])

    def test_invitation_escapes_names_titles_and_links(self):
        html = render_to_string('engagement_api/attendee_invitation_email.html', {
            'recipient_name': '<img src=x onerror=alert(1)>', 'form_title': '<script>bad</script>',
            'message': '<img src=x onerror=alert(1)>\n<script>bad</script>',
            'form_link': 'https://example.test/form#token=synthetic&context="quoted"',
            'expiry_days': 30, 'logo_cid': api.EVENT_LOGO_CID,
        })
        self.assertNotIn('<script>', html)
        self.assertNotIn('<img src=x', html)
        self.assertIn('&lt;script&gt;bad&lt;/script&gt;', html)
        self.assertIn('&amp;context=&quot;quoted&quot;', html)

    def test_saved_email_is_form_scoped_and_used_for_sends_and_retries(self):
        payload = {'subject': 'Your thoughts on {{form_title}}', 'body': 'Dear {{recipient_name}},\n\nYour opinion matters.'}
        request = self.factory.patch('/', json.dumps(payload), content_type='application/json')
        self.assertEqual(attendee_emails.email_setting(request, self.form.id).status_code, 200)
        other = FeedbackForm.objects.create(title='Other', form_type=api.FORM_TYPE, created_by='Reviewer')
        self.assertEqual(attendee_emails.saved_copy(other)['subject'], attendee_emails.DEFAULT_SUBJECT)
        self.prepare(); self.mail.return_value = (False, 'graph 429: rate limited'); api.send_pending(self.form.id)
        self.assertEqual(self.mail.call_args.kwargs['subject'], 'Your thoughts on Workshop feedback')
        self.assertIn('Dear Guest,', self.mail.call_args.kwargs['html_body'])
        self.mail.return_value = (True, 'ok'); api.send_pending(self.form.id)
        self.assertIn('Your opinion matters.', self.mail.call_args.kwargs['text_body'])
        self.assertEqual(FeedbackAttendeeEmailSetting.objects.count(), 1)

    def test_email_preview_uses_the_send_renderer_without_saving_or_minting_tokens(self):
        payload = {'action': 'preview', 'subject': 'Hello {{recipient_name}}', 'body': '<script>bad</script>\n{{form_title}}'}
        response = attendee_emails.email_setting(self.request(payload), self.form.id)
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)
        self.assertEqual(data['subject'], 'Hello Example attendee')
        self.assertIn('&lt;script&gt;bad&lt;/script&gt;', data['html'])
        self.assertIn('src="data:image/png;base64,', data['html'])
        self.assertNotIn('#token=', data['html'])
        preview_link = f'/engagement/reports/feedback/forms/{self.form.id}/preview'
        self.assertEqual(data['html'].count(f'href="{preview_link}" target="_blank" rel="noopener noreferrer"'), 1)
        self.assertEqual(data['html'].count(preview_link), 1)
        self.assertNotIn('If the button does not work', data['html'])
        self.assertNotIn('href="#feedback-preview"', data['html'])
        self.assertFalse(FeedbackAttendeeEmailSetting.objects.exists())
        self.assertFalse(FeedbackEventRecipient.objects.exists()); self.mail.assert_not_called()

    def test_email_preview_and_invitation_work_in_backend_only_package(self):
        # Docker's build context contains backend/, without a frontend sibling.
        # Stage the real app files and assets, excluding Python caches.
        source = Path(event_emails.__file__).resolve().parent
        with TemporaryDirectory() as folder:
            root = Path(folder)
            package = root / 'app' / 'engagement_api'
            shutil.copytree(source, package, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
            self.assertFalse((root / 'frontend').exists())
            self.assertFalse((root / 'app' / 'frontend').exists())
            event_emails._event_logo_bytes.cache_clear()
            try:
                with patch.object(event_emails, '__file__', str(package / 'event_emails.py')):
                    payload = {'action': 'preview', 'subject': 'Invitation', 'body': 'Welcome'}
                    result = attendee_emails.email_setting(self.request(payload), self.form.id)
                    self.assertEqual(result.status_code, 200)
                    html = json.loads(result.content)['html']
                    self.assertIn('src="data:image/png;base64,', html)
                    self.assertIn('Open feedback form', html)
                    self.assertFalse(FeedbackEventRecipient.objects.exists())
                    self.assertFalse(FeedbackAttendeeEmailSetting.objects.exists())
                    self.mail.assert_not_called()
                    self.prepare(); result = api.send_pending(self.form.id)
                    self.assertEqual((result['sent'], result['failed']), (1, 0))
                    attachment, = self.mail.call_args.kwargs['attachments']
                    self.assertTrue(attachment['is_inline'])
                    self.assertTrue(attachment['content'].startswith(b'\x89PNG\r\n\x1a\n'))
                    # The same logo reader serves normal event feedback and RSVP.
                    event = Event.objects.create(title='Example event', description='', date='1 Dec 2026',
                                                 time='', location='Online', type='online', organizer='Reviewer')
                    event_guest = FeedbackEventRecipient.objects.create(
                        event=event, attendee_name='Event guest', attendee_email='event@example.test',
                    )
                    event_feedback.send_event_invitations(event, [event_guest])
                    event_guest.refresh_from_db()
                    self.assertEqual(event_guest.invite_status, 'sent')
                    rsvp_form = FeedbackForm.objects.create(
                        title='Example RSVP', form_type='event_rsvp', status='published', created_by='Reviewer',
                    )
                    campaign = EventRsvpCampaign.objects.create(event=event, form=rsvp_form, created_by='Reviewer')
                    rsvp_guest = EventRsvpRecipient.objects.create(
                        campaign=campaign, recipient_name='RSVP guest', recipient_email='rsvp@example.test',
                    )
                    event_rsvp.send_invitations(campaign, [rsvp_guest])
                    rsvp_guest.refresh_from_db()
                    self.assertEqual(rsvp_guest.invite_status, 'sent')
                    self.assertEqual(self.mail.call_count, 3)
                    for sent in self.mail.call_args_list:
                        self.assertEqual(sent.kwargs['attachments'][0]['content'], attachment['content'])
            finally:
                event_emails._event_logo_bytes.cache_clear()

    def test_email_setting_rejects_invalid_copy_and_unapproved_fields(self):
        cases = [{'subject': '', 'body': 'Valid'}, {'subject': 'Bad\nheader', 'body': 'Valid'},
                 {'subject': 'Valid', 'body': ''}, {'subject': 'Valid', 'body': 'A' * 10001},
                 {'subject': 'Valid', 'body': '{{unknown_variable}}'},
                 {'subject': 'Valid', 'body': 'Valid', 'recipient': 'other@example.test'}]
        for payload in cases:
            with self.subTest(payload=payload.keys()):
                request = self.factory.patch('/', json.dumps(payload), content_type='application/json')
                self.assertEqual(attendee_emails.email_setting(request, self.form.id).status_code, 400)
        self.assertFalse(FeedbackAttendeeEmailSetting.objects.exists())

    def test_incomplete_personalised_fields_cannot_be_saved_previewed_or_sent(self):
        broken = ['{{form_title}', '{form_title}}', '{{form_title', 'form_title}}',
                  'form_title', '{{recipient_name}', '{{unknown}}', '{{{form_title}}}']
        for token in broken:
            with self.subTest(token=token):
                for field in ['subject', 'body']:
                    copy = {'subject': 'Invitation', 'body': 'Hello', field: token}
                    request = self.factory.patch('/', json.dumps(copy), content_type='application/json')
                    self.assertEqual(attendee_emails.email_setting(request, self.form.id).status_code, 400)
                    response = attendee_emails.email_setting(self.request({**copy, 'action': 'preview'}), self.form.id)
                    self.assertEqual(response.status_code, 400)
        self.assertFalse(FeedbackAttendeeEmailSetting.objects.exists()); self.mail.assert_not_called()
        self.prepare()
        FeedbackAttendeeEmailSetting.objects.create(form=self.form, subject='Broken {{form_title}', body='Hello', updated_by='Test')
        # Older saved text remains readable so staff can repair it, but cannot send.
        self.assertEqual(attendee_emails.email_setting(self.factory.get('/'), self.form.id).status_code, 200)
        response = api.roster(self.request({'action': 'retry'}), self.form.id)
        self.assertEqual(response.status_code, 400); self.mail.assert_not_called()

    def test_personalised_fields_can_be_removed_completely_or_kept_with_spaces(self):
        for body in ['A message without personalised fields.', 'We discussed sets {a, b}.',
                     'Hello {{ recipient_name }}, about {{ form_title }}']:
            self.assertEqual(attendee_emails.clean_copy({'subject': 'Invitation', 'body': body})['body'], body)

    def test_email_settings_enforce_staff_roles_and_form_type(self):
        for actor, expected in [(None, 401), (SimpleNamespace(role='learner'), 403), (SimpleNamespace(role='employer'), 403)]:
            self.actor = actor
            self.assertEqual(attendee_emails.email_setting(self.factory.get('/'), self.form.id).status_code, expected)
        self.actor = SimpleNamespace(role='staff')
        self.assertEqual(attendee_emails.email_setting(self.factory.get('/'), self.form.id + 999).status_code, 404)
        self.form.form_type = 'general'; self.form.save()
        self.assertEqual(attendee_emails.email_setting(self.factory.get('/'), self.form.id).status_code, 404)

    def test_email_settings_database_failure_is_not_reported_as_a_saved_default(self):
        from django.db import DatabaseError
        with patch.object(attendee_emails.FeedbackAttendeeEmailSetting.objects, 'filter', side_effect=DatabaseError):
            response = attendee_emails.email_setting(self.factory.get('/'), self.form.id)
        self.assertEqual(response.status_code, 503)

    def test_personalization_is_one_pass_and_never_injects_subject_headers(self):
        subject, text, html = attendee_emails.render_invitation(self.form, '{{form_title}}\r\nName', '#preview',
            {'subject': 'To {{recipient_name}}', 'body': 'Hello {{recipient_name}}'})
        self.assertNotIn('\n', subject); self.assertNotIn('\r', subject)
        self.assertIn('{{form_title}}', text)
        self.assertIn('{{form_title}}', html)

    def test_reimport_preview_uses_the_existing_assignment_channel(self):
        self.prepare()
        LoginAccount.objects.bulk_create([LoginAccount(subject_type='learner', subject_id=22, email='guest@example.test', role='learner')])
        preview = api.parse_attendees(self.csv('Name,Email\nGuest,guest@example.test\n'), form_id=self.form.id)
        self.assertEqual((preview['guestCount'], preview['learnerCount']), (1, 0))

    def test_mail_failure_is_visible_and_retry_does_not_resend_success(self):
        self.prepare('Name,Email\nA,a@example.test\nB,b@example.test\n')
        self.mail.side_effect = [(True, 'ok'), (False, 'graph 429: rate limited')]
        result = api.send_pending(self.form.id)
        self.assertEqual((result['sent'], result['failed'], result['remaining']), (1, 1, 1))
        first_hash = self.form.attendee_recipients.get(attendee_email='a@example.test').token_hash
        self.mail.side_effect = None
        self.assertEqual(api.send_pending(self.form.id)['sent'], 1)
        self.assertEqual(self.form.attendee_recipients.get(attendee_email='a@example.test').token_hash, first_hash)

    def test_unconfirmed_invites_keep_the_link_and_are_excluded_from_bulk_retries(self):
        self.prepare()
        event = Event.objects.create(title='Synthetic event', description='', date='', time='',
                                     location='', type='online', organizer='Reviewer')
        guest = FeedbackEventRecipient.objects.create(event=event, attendee_name='Guest', attendee_email='event@example.test')
        rsvp_form = FeedbackForm.objects.create(title='RSVP', form_type='event_rsvp', status='published', created_by='Reviewer')
        campaign = EventRsvpCampaign.objects.create(event=event, form=rsvp_form, created_by='Reviewer')
        rsvp = EventRsvpRecipient.objects.create(campaign=campaign, recipient_name='Guest', recipient_email='rsvp@example.test')

        self.mail.side_effect = [(False, 'timed out'), RuntimeError('unconfirmed'), (False, 'graph 503: unavailable')]
        self.assertEqual(api.send_pending(self.form.pk)['uncertain'], 1)
        for view, payload in ((public.event_campaign, {}), (event_rsvp_views.campaign, {'action': 'send'})):
            response = view(self.request(payload), str(event.pk))
            self.assertEqual((response.status_code, json.loads(response.content)['uncertain']), (200, 1))

        online = self.form.attendee_recipients.get(learner_id='')
        rows = [online, guest, rsvp]
        for row in rows:
            row.refresh_from_db()
        original_tokens = [row.token_hash for row in rows]
        self.assertTrue(all(original_tokens))
        self.assertTrue(all(row.invite_status == 'uncertain' for row in rows))

        self.mail.reset_mock(side_effect=True)
        self.assertEqual(api.send_pending(self.form.pk)['remaining'], 0)
        for view, payload in ((public.event_campaign, {}), (event_rsvp_views.campaign, {'action': 'send'})):
            response = view(self.request({**payload, 'resendAll': True}), str(event.pk))
            self.assertEqual((response.status_code, json.loads(response.content)['attempted']), (200, 0))
        self.mail.assert_not_called()
        for row, token in zip(rows, original_tokens):
            row.refresh_from_db()
            self.assertEqual((row.invite_status, row.token_hash), ('uncertain', token))

    def test_public_guest_read_save_continue_submit_and_duplicate_submission(self):
        self.prepare(); api.send_pending(self.form.id); token = self.token()
        data = json.loads(public.public_event_access(self.request({'action': 'read'}, token)).content)
        self.assertEqual([item['id'] for item in data['forms']], [self.form.id])
        self.assertEqual(data['formType'], api.FORM_TYPE)
        payload = {'formId': self.form.id, 'answers': {str(self.question.id): 'Helpful'}, 'submit': False}
        self.assertEqual(public.public_event_access(self.request(payload, token)).status_code, 200)
        response = public.public_event_access(self.request({'formId': self.form.id, 'answers': {}, 'submit': True}, token))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(FeedbackResponse.objects.get().status, 'completed')
        self.assertEqual(public.public_event_access(self.request(payload, token)).status_code, 409)

    def test_staff_responses_distinguish_guest_learner_and_masked_identity(self):
        self.prepare(); api.send_pending(self.form.id)
        result = public.public_event_access(self.request({
            'formId': self.form.id, 'answers': {str(self.question.id): 'Useful workshop'}, 'submit': True,
        }, self.token()))
        self.assertEqual(result.status_code, 200)
        guest_response = FeedbackResponse.objects.get()
        learner_response = FeedbackResponse.objects.create(
            form=self.form, event_recipient=self.form.attendee_recipients.get(learner_id='11'),
            learner_id='11', learner_name='Example learner',
        )
        result = feedback.responses_collection(self.factory.get('/'))
        self.assertEqual(result.status_code, 200)
        identities = {row['id']: row['learnerId'] for row in json.loads(result.content)['responses']}
        self.assertEqual(identities, {guest_response.id: '', learner_response.id: '11'})
        for response in (guest_response, learner_response):
            result = feedback.response_detail(self.factory.get('/'), response.id)
            self.assertEqual(result.status_code, 200)
            self.assertEqual(json.loads(result.content)['response']['learnerId'], identities[response.id])
        self.form.anonymous_responses = True; self.form.save()
        result = feedback.responses_collection(self.factory.get('/'))
        self.assertTrue(all(row['learnerId'] is None for row in json.loads(result.content)['responses']))
        self.mail.assert_called_once()

    def test_guest_cannot_access_other_form_or_question(self):
        self.prepare(); api.send_pending(self.form.id); token = self.token()
        for payload, expected in [({'formId': self.form.id + 1, 'answers': {}, 'submit': True}, 404),
                                  ({'formId': self.form.id, 'answers': {'99999': 'wrong'}}, 400),
                                  ({'formId': self.form.id, 'answers': {}, 'submit': True}, 400)]:
            self.assertEqual(public.public_event_access(self.request(payload, token)).status_code, expected)
        self.assertFalse(FeedbackResponse.objects.exists())

    def test_expired_revoked_future_and_closed_forms_reject_guest_access(self):
        self.prepare(); api.send_pending(self.form.id); token = self.token()
        row = self.guest()
        for change in [{'token_expires_at': timezone.now() - timedelta(seconds=1)}, {'revoked_at': timezone.now()}]:
            original = {key: getattr(row, key) for key in change}
            FeedbackEventRecipient.objects.filter(pk=row.pk).update(**change)
            self.assertEqual(public.public_event_access(self.request({'action': 'read'}, token)).status_code, 404)
            FeedbackEventRecipient.objects.filter(pk=row.pk).update(**original)
        for change in [{'status': 'closed'}, {'start_date': timezone.now() + timedelta(days=1)}]:
            original = {key: getattr(self.form, key) for key in change}
            FeedbackForm.objects.filter(pk=self.form.pk).update(**change)
            self.assertEqual(public.public_event_access(self.request({'action': 'read'}, token)).status_code, 404)
            FeedbackForm.objects.filter(pk=self.form.pk).update(**original)

    def test_learner_ownership_list_detail_and_submit_for_both_learner_types(self):
        self.prepare()
        recipient = self.form.attendee_recipients.get(learner_id='11')
        self.assertIsNone(feedback._learner_feedback_context('99', form_id=self.form.id, event_recipient_id=recipient.id)[0])
        self.assertIsNone(feedback._learner_feedback_context('11', form_id=self.form.id + 1, event_recipient_id=recipient.id)[0])
        self.actor = SimpleNamespace(role='learner', subject_type='learner', subject_id=11, display_name='Learner')
        with patch.object(feedback, 'sync_module_feedback'), patch.object(feedback, '_sync_review_feedback_deliveries'):
            result = feedback.learner_forms(self.factory.get('/'))
        self.assertEqual(json.loads(result.content)['forms'][0]['eventRecipientId'], recipient.id)
        detail = feedback.learner_form_detail(self.factory.get('/'), pk=self.form.id, event_recipient_id=recipient.id)
        self.assertEqual(detail.status_code, 200)
        for kind in ['commercial', 'apprenticeship']:
            with self.subTest(kind=kind), patch.object(feedback.EnrolmentUser.all_learners, 'get', return_value=SimpleNamespace(username='Learner', programme='Course', learner_type=kind)):
                request = self.request({'answers': {str(self.question.id): kind}, 'submit': False})
                result = feedback.learner_response_save(request, pk=self.form.id, event_recipient_id=recipient.id)
                self.assertEqual(result.status_code, 200)
        self.assertEqual(FeedbackResponse.objects.get().learner_id, '11')

    def test_staff_endpoint_enforces_roles_preview_has_no_effects_and_import_distributes(self):
        for actor, expected in [(None, 401), (SimpleNamespace(role='learner'), 403), (SimpleNamespace(role='employer'), 403)]:
            self.actor = actor
            self.assertEqual(api.roster(self.factory.get('/'), self.form.id).status_code, expected)
        self.actor = SimpleNamespace(role='admin')
        response = api.roster(self.factory.post('/', {'file': self.csv(), 'preview': 'true'}), self.form.id)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(FeedbackEventRecipient.objects.count(), 0); self.mail.assert_not_called()
        response = api.roster(self.factory.post('/', {'file': self.csv(), 'preview': 'false'}), self.form.id)
        self.assertEqual(json.loads(response.content)['added'], 2)
        self.assertEqual(self.mail.call_count, 1)

    def test_another_learner_cannot_read_or_write_the_assignment(self):
        self.prepare()
        recipient = self.form.attendee_recipients.get(learner_id='11')
        self.actor = SimpleNamespace(role='learner', subject_type='learner', subject_id=99, display_name='Other learner')
        self.assertEqual(feedback.learner_form_detail(self.factory.get('/'), pk=self.form.id, event_recipient_id=recipient.id).status_code, 404)
        self.assertEqual(feedback.learner_response_save(self.request({'answers': {}, 'submit': True}), pk=self.form.id, event_recipient_id=recipient.id).status_code, 404)
        self.assertFalse(FeedbackResponse.objects.exists())

    def test_email_batch_is_bounded_and_pending_can_continue_without_retrying_failures(self):
        self.prepare('Name,Email\n' + ''.join(f'Guest {i},guest{i}@example.test\n' for i in range(102)))
        self.mail.return_value = (False, 'graph 429: rate limited')
        first = api.send_pending(self.form.id)
        self.assertEqual((first['failed'], first['pending'], self.mail.call_count), (100, 2, 100))
        self.mail.return_value = (True, 'ok')
        second = api.send_pending(self.form.id, retry_failed=False)
        self.assertEqual((second['sent'], second['pending'], second['remaining']), (2, 0, 100))

    def test_draft_import_rejected_and_rosters_are_scoped_by_form(self):
        self.prepare()
        other = FeedbackForm.objects.create(title='Other', form_type=api.FORM_TYPE, status='draft', created_by='Reviewer')
        self.assertEqual(api.roster(self.factory.post('/', {'file': self.csv(), 'preview': 'false'}), other.id).status_code, 409)
        other.status = 'published'; other.save()
        preview = api.parse_attendees(self.csv('Name,Email\nGuest,guest@example.test\n'))
        api.import_attendees(other.id, preview)
        self.assertEqual(other.attendee_recipients.count(), 1)
        self.assertEqual(self.form.attendee_recipients.count(), 2)

    def test_reporting_counts_includes_guests_and_uses_recipient_identity(self):
        self.prepare()
        counts = form_report_counts([self.form], versioned_types=feedback.VERSIONED_FORM_TYPES, employer_type='post_progress_review_employer')
        self.assertEqual(counts[self.form.id]['assigned'], 2)
        self.assertEqual(feedback._assigned_count(self.form), 2)
        report = question_analytics([self.form.id], dashboard=True)
        self.assertEqual(report['coverage']['assigned'], 2)

    def test_existing_event_guest_flow_still_works(self):
        event = Event.objects.create(title='Event', description='', date='30 Nov 2026', time='', location='Online', type='online', organizer='Reviewer')
        form = FeedbackForm.objects.create(title='Event feedback', form_type='post_event', status='published', created_by='Reviewer')
        FeedbackEventCampaign.objects.create(event=event, form=form, created_by='Reviewer')
        row = FeedbackEventRecipient.objects.create(event=event, attendee_name='Event guest', attendee_email='event@example.test')
        event_feedback.send_event_invitations(event, [row])
        token = self.token()
        response = public.public_event_access(self.request({'action': 'read'}, token))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content)['forms'][0]['id'], form.id)

    def test_photo_question_is_rejected_clearly(self):
        self.question.question_type = 'photo_upload'; self.question.save()
        with self.assertRaisesRegex(ValueError, 'photo uploads'):
            feedback._validate_published_scoring(self.form)
