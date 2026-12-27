"""Compact reporting parity on synthetic, isolated in-memory records."""
from datetime import datetime, timezone
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from django.apps import apps
from django.db import connection, transaction
from django.test import RequestFactory, override_settings
from django.test.utils import CaptureQueriesContext

from . import feedback
from .feedback_analytics import question_analytics
from .feedback_insights import submission_period
from .models import FeedbackAnswer, FeedbackForm, FeedbackQuestion, FeedbackResponse, FeedbackSection


class FeedbackReportingTests(unittest.TestCase):
    def setUp(self):
        assert connection.vendor == 'sqlite' and connection.settings_dict['NAME'] == ':memory:'
        with connection.cursor() as cursor:
            for model in reversed(list(apps.get_app_config('engagement_api').get_models())):
                cursor.execute(f'DELETE FROM {connection.ops.quote_name(model._meta.db_table)}')
        self.form = FeedbackForm.objects.create(title='Synthetic session feedback', form_type='post_lecture',
            status='published', created_by='Synthetic reviewer', group_id='g1', module_catalogue_id='m1',
            version=1, is_current=False)
        section = FeedbackSection.objects.create(form=self.form, title='Experience')
        self.questions = [
            FeedbackQuestion.objects.create(section=section, question_type='rating', question_text='Rating',
                config={'analytics': {'importance': 'critical'}}),
            FeedbackQuestion.objects.create(section=section, question_type='number', question_text='Lower is better',
                config={'analytics': {'importance': 'low', 'scoring': 'lower', 'scoreMin': 0, 'scoreMax': 100}}),
            FeedbackQuestion.objects.create(section=section, question_type='rating', question_text='Excluded',
                config={'analytics': {'includeInOverall': False}}),
            FeedbackQuestion.objects.create(section=section, question_type='long_text', question_text='Comment'),
        ]
        self.positive = self.add_response('positive', [5, 0, 1, 'Good'])
        self.neutral = self.add_response('neutral', [4, 100, 5, 'Okay'])
        self.negative = self.add_response('negative', [1, 0, 5, 'Concern'])
        self.unscored = self.add_response('unscored', [None, None, None, 'Narrative only'])
        self.unanswered = self.add_response('unanswered', [])
        self.add_response('outside', [1, 100], at='2026-10-26T00:00:00+00:00')
        self.add_response('draft', [1, 100], completed=False)
        # Current versions must not hide completed responses to older versions.
        FeedbackForm.objects.create(title=self.form.title, form_type='post_lecture', status='published',
            created_by='Synthetic reviewer', template_key=self.form.template_key, version=2)
        self.period = submission_period('2026-10-25', '2026-10-25')
        self.scope = {'excluded_form_title_pattern': feedback.QUALITY_DASHBOARD_HIDDEN_FORM_TITLE_PATTERN}

    def add_response(self, learner, values, *, form=None, at='2026-10-25T00:30:00+00:00', completed=True):
        form = form or self.form
        # Bypass submission automation: this fixture creates saved evidence only.
        response = FeedbackResponse.objects.create(form=form, learner_id=learner,
            learner_name=f'Synthetic {learner}', status='in_progress', submitted_at=datetime.fromisoformat(at))
        if completed:
            FeedbackResponse.objects.filter(pk=response.pk).update(status='completed')
        FeedbackAnswer.objects.bulk_create([
            FeedbackAnswer(response=response, question=question, answer=value)
            for question, value in zip(self.questions, values) if value is not None
        ])
        return response

    def reports(self, **filters):
        scope = {**self.scope, **self.period, **filters}
        full = question_analytics(dashboard=True, **scope)['insights']['classification']
        compact = question_analytics(classifications_only=True, **scope)['insights']['classification']
        self.assertEqual(compact, full)
        return compact

    def test_classifications_match_full_report_with_weighting_zero_answers_and_historical_forms(self):
        report = self.reports()
        self.assertEqual((report['positive'], report['neutral'], report['negative'], report['unscored']), (1, 1, 1, 2))
        scores = {row['responseId']: row['score'] for row in report['responses']}
        self.assertEqual(scores[self.negative.pk], 20)
        self.assertEqual(scores[self.neutral.pk], 60)
        self.assertEqual(scores[self.positive.pk], 100)

    def test_each_class_filter_and_empty_result_match_full_report(self):
        for classification in ('positive', 'neutral', 'negative', 'unscored'):
            with self.subTest(classification=classification):
                report = self.reports(classification=classification)
                self.assertTrue(all(row['classification'] == classification for row in report['responses']))
        self.assertEqual(self.reports(group_id='missing')['total'], 0)

    def test_scopes_anonymity_and_hidden_forms_match_full_report(self):
        other = FeedbackForm.objects.create(title='Synthetic employer feedback',
            form_type='post_progress_review_employer', anonymous_responses=True, status='published',
            created_by='Synthetic reviewer', group_id='g2', module_catalogue_id='m2')
        self.add_response('employer', [], form=other)
        hidden = FeedbackForm.objects.create(title='Hidden (T)', status='published', created_by='Synthetic reviewer')
        self.add_response('hidden', [], form=hidden)
        self.assertEqual(self.reports(group_id='g1', module_id='m1')['total'], 5)
        report = self.reports(group_id='g2', module_id='m2')
        self.assertEqual(report['total'], 1)
        self.assertEqual(report['responses'][0]['respondent'], 'Anonymous employer')
        self.assertNotIn(hidden.pk, {row['formId'] for row in self.reports()['responses']})

    def test_dst_period_boundaries_preserve_the_business_calendar_day(self):
        included = self.add_response('at-start', [1, 100], at='2026-10-24T23:00:00+00:00')
        excluded = self.add_response('before-start', [1, 100], at='2026-10-24T22:59:59+00:00')
        ids = {row['responseId'] for row in self.reports()['responses']}
        self.assertIn(included.pk, ids)
        self.assertNotIn(excluded.pk, ids)

    def test_compact_report_uses_fewer_queries_and_never_writes(self):
        with CaptureQueriesContext(connection) as full:
            question_analytics(dashboard=True, **self.scope, **self.period)
        with CaptureQueriesContext(connection) as compact:
            question_analytics(classifications_only=True, **self.scope, **self.period)
        self.assertLess(len(compact), len(full))
        self.assertEqual(len(compact), 3)  # responses, questions and submitted answers
        self.assertTrue(all(row['sql'].lstrip().upper().startswith('SELECT') for row in compact))

    def test_compact_report_does_not_transfer_form_instructions_or_assignment_metadata(self):
        FeedbackForm.objects.filter(pk=self.form.pk).update(instructions='unused large text ' * 2000)
        with CaptureQueriesContext(connection) as captured:
            compact = question_analytics(classifications_only=True, **self.scope, **self.period)
        self.assertEqual(len(captured), 3)
        for query in captured:
            projection = query['sql'].split(' FROM ', 1)[0]
            self.assertNotIn('"instructions"', projection)
            self.assertNotIn('"attendance_reference"', projection)
        self.assertEqual(compact['insights']['classification'], self.reports())

    def test_form_counters_match_existing_rules_without_join_multiplication(self):
        from .models import (Event, FeedbackAssignment, FeedbackDelivery, FeedbackDeliveryRecipient,
                             FeedbackReviewDelivery, FeedbackEmployerReviewDelivery, FeedbackEventCampaign,
                             FeedbackEventRecipient)
        from .form_reporting import form_report_counts
        current = FeedbackForm.objects.get(template_key=self.form.template_key, is_current=True)
        employer = FeedbackForm.objects.create(title='Employer', form_type='post_progress_review_employer', created_by='Staff')
        event_form = FeedbackForm.objects.create(title='Event', form_type='post_event', created_by='Staff')
        for form, target in ((self.form, 'same'), (current, 'same'), (current, 'second')):
            FeedbackAssignment.objects.create(form=form, target_type='learner', target_id=target, assigned_by='Staff')
        for index, form in enumerate((self.form, current)):
            delivery = FeedbackDelivery.objects.create(form=form, occurrence_key=f'synthetic-{index}',
                module_catalogue_id='module', available_at=datetime.now(timezone.utc))
            for learner in ('active-a', 'active-b'):
                FeedbackDeliveryRecipient.objects.create(delivery=delivery, learner_id=learner)
            FeedbackDeliveryRecipient.objects.create(delivery=delivery, learner_id='revoked', revoked_at=datetime.now(timezone.utc))
            FeedbackReviewDelivery.objects.create(form=form, source_review_id=index, learner_id='review',
                review_type='PR', completed_at=datetime.now(timezone.utc))
        FeedbackEmployerReviewDelivery.objects.create(form=employer, source_review_id=50, learner_id='employer',
            review_type='PR', completed_at=datetime.now(timezone.utc))
        FeedbackReviewDelivery.objects.create(form=employer, source_review_id=51, learner_id='ignored',
            review_type='PR', completed_at=datetime.now(timezone.utc))
        event = Event.objects.create(title='Synthetic event', description='', date='2 Dec 2026', time='',
            location='Online', type='online', organizer='Staff')
        for _ in range(2):
            FeedbackEventCampaign.objects.create(event=event, form=event_form, created_by='Staff')
        FeedbackEventRecipient.objects.create(event=event, attendee_name='Guest', attendee_email='guest@example.test')
        FeedbackEventRecipient.objects.create(event=event, attendee_name='Revoked', attendee_email='revoked@example.test',
            revoked_at=datetime.now(timezone.utc))
        forms = [self.form, current, employer, event_form]
        expected = {form.id: feedback.form_dict(form) for form in forms}
        with CaptureQueriesContext(connection) as captured:
            counts = form_report_counts(forms, versioned_types=feedback.VERSIONED_FORM_TYPES,
                                        employer_type=feedback.EMPLOYER_REVIEW_FORM_TYPE)
        self.assertEqual(len(captured), 3)
        for form in forms:
            self.assertEqual(counts[form.id]['assigned'], expected[form.id]['assignedCount'])
            self.assertEqual(counts[form.id]['started'], expected[form.id]['startedCount'])
            self.assertEqual(counts[form.id]['completed'], expected[form.id]['responseCount'])
            if form.form_type in feedback.VERSIONED_FORM_TYPES:
                self.assertEqual(counts[form.id]['history'], feedback._form_has_history(form))
        self.assertEqual(counts[current.id]['assigned'], 8)
        self.assertEqual(counts[employer.id]['assigned'], 1)
        self.assertEqual(counts[event_form.id]['assigned'], 1)
        self.add_response('new-completed', [], form=current)
        refreshed = form_report_counts([current], versioned_types=feedback.VERSIONED_FORM_TYPES,
                                       employer_type=feedback.EMPLOYER_REVIEW_FORM_TYPE)
        self.assertEqual(refreshed[current.id]['completed'], counts[current.id]['completed'] + 1)

    def test_form_detail_preserves_the_structure_and_counts_with_bounded_reads(self):
        expected = feedback.form_dict(feedback._forms_queryset().get(pk=self.form.pk), include_structure=True)
        with patch('engagement_api.permissions.authenticate_request', return_value=SimpleNamespace(role='staff')), \
                CaptureQueriesContext(connection) as captured:
            response = feedback.form_detail(RequestFactory().get('/'), self.form.pk)
        self.assertEqual(json.loads(response.content)['form'], expected)
        self.assertLessEqual(len(captured), 6)

    def test_forms_collection_preserves_counts_and_sync_with_five_reads(self):
        expected = [feedback.form_dict(form) for form in feedback._forms_queryset(current_only=True, prefetch=False)]
        with patch('engagement_api.permissions.authenticate_request', return_value=SimpleNamespace(role='staff')), \
                patch.object(feedback, 'sync_module_feedback') as synchronize, CaptureQueriesContext(connection) as captured:
            response = feedback.forms_collection(RequestFactory().get('/'))
        synchronize.assert_called_once_with()
        self.assertEqual(json.loads(response.content)['forms'], expected)
        self.assertEqual(len(captured), 5)

    def test_response_list_keeps_all_metadata_without_loading_form_instructions(self):
        with patch('engagement_api.permissions.authenticate_request', return_value=SimpleNamespace(role='staff')), \
                CaptureQueriesContext(connection) as captured:
            response = feedback.responses_collection(RequestFactory().get('/'))
        rows = json.loads(response.content)['responses']
        self.assertEqual(len(rows), FeedbackResponse.objects.count())
        row = next(item for item in rows if item['id'] == self.negative.pk)
        self.assertEqual((row['learnerName'], row['formTitle'], row['status']),
                         (self.negative.learner_name, self.form.title, 'completed'))
        self.assertEqual(row['activity'], {'kind': 'lecture', 'title': 'Lecture details not recorded', 'date': None, 'tutorName': ''})
        self.assertIsNone(row['assignedAt'])
        self.assertEqual(len(captured), 2)
        self.assertNotIn('"instructions"', captured[0]['sql'].split(' FROM ', 1)[0])

    def test_all_learner_assignment_is_counted_once_per_template_family(self):
        from .models import FeedbackAssignment
        from .form_reporting import form_report_counts
        current = FeedbackForm.objects.get(template_key=self.form.template_key, is_current=True)
        for form in (self.form, current):
            FeedbackAssignment.objects.create(form=form, target_type='all_learners', assigned_by='Staff')
        with patch('engagement_api.form_reporting.EnrolmentUser.all_learners.count', return_value=17) as count:
            result = form_report_counts([current], versioned_types=feedback.VERSIONED_FORM_TYPES,
                                        employer_type=feedback.EMPLOYER_REVIEW_FORM_TYPE)
        count.assert_called_once_with()
        self.assertEqual(result[current.id]['assigned'], 17)

    def test_compact_endpoint_skips_dashboard_directories_and_keeps_staff_gate(self):
        factory = RequestFactory()
        params = {'classificationsOnly': '1', 'submittedFrom': '2026-10-25', 'submittedTo': '2026-10-25',
                  'classification': 'negative', 'groupId': 'g1', 'moduleId': 'm1'}
        with patch('engagement_api.permissions.authenticate_request', return_value=SimpleNamespace(role='staff')), \
                patch('engagement_api.feedback_analytics.dashboard_groups') as groups, \
                patch('engagement_api.feedback_analytics.dashboard_modules') as modules:
            response = feedback.insights_dashboard(factory.get('/', params))
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)['analytics']
        self.assertEqual(set(data), {'insights'})
        self.assertEqual(data['insights']['classification']['negative'], 1)
        groups.assert_not_called()
        modules.assert_not_called()
        for role in ('learner', 'employer', None):
            with self.subTest(role=role), patch('engagement_api.permissions.authenticate_request',
                    return_value=SimpleNamespace(role=role) if role else None):
                self.assertEqual(feedback.insights_dashboard(factory.get('/', params)).status_code, 403 if role else 401)

    def test_learner_list_batches_assignments_and_events_without_mixing_recipients(self):
        from .models import (Event, FeedbackAssignment, FeedbackDelivery, FeedbackDeliveryRecipient,
                             FeedbackEventCampaign, FeedbackEventRecipient)

        now = datetime.now(timezone.utc)
        for index in range(12):
            delivery = FeedbackDelivery.objects.create(form=self.form, module_catalogue_id='m1',
                occurrence_key=f'session-{index}', starts_at=now, available_at=now)
            FeedbackDeliveryRecipient.objects.create(delivery=delivery, learner_id='15')
        general = []
        event_form = FeedbackForm.objects.create(title='Event feedback', form_type='post_event',
                                                 status='published', created_by='Staff')
        for index in range(5):
            form = FeedbackForm.objects.create(title=f'General {index}', form_type='general',
                                               status='published', created_by='Staff')
            general.append(form)
            FeedbackAssignment.objects.create(form=form, target_type='learner', target_id='16', assigned_by='Staff')
            FeedbackAssignment.objects.create(form=form, target_type='learner', target_id='15', assigned_by='Staff')
            event = Event.objects.create(title=f'Event {index}', type='online', organizer='Staff')
            FeedbackEventCampaign.objects.create(event=event, form=event_form, created_by='Staff')
            recipient = FeedbackEventRecipient.objects.create(event=event, learner_id='15', invite_status='sent')
            other = FeedbackEventRecipient.objects.create(event=event, learner_id='16')
            FeedbackResponse.objects.create(form=event_form, event_recipient=other, learner_id='16', status='completed')
        FeedbackAssignment.objects.create(form=general[0], target_type='all_learners', assigned_by='Staff', due_date=now)
        FeedbackResponse.objects.create(form=general[0], learner_id='15', status='completed')
        FeedbackResponse.objects.create(form=event_form, event_recipient=recipient, learner_id='15', status='in_progress')

        for role in ('learner', 'admin'):
            with self.subTest(role=role):
                account = SimpleNamespace(role=role, subject_type=role, subject_id=15)
                request = RequestFactory().get('/', {'learnerId': '16' if role == 'learner' else '15'})
                with patch('engagement_api.permissions.authenticate_request', return_value=account), \
                        patch.object(feedback, 'run_sync'), CaptureQueriesContext(connection) as queries:
                    response = feedback.learner_forms(request)
                self.assertEqual(response.status_code, 200)
                rows = json.loads(response.content)['forms']
                self.assertEqual(len(rows), 22)
                first = next(row for row in rows if row['id'] == general[0].id)
                self.assertIsNone(first['dueDate'])
                self.assertEqual(first['status'], 'completed')
                events = [row for row in rows if row['formType'] == 'post_event']
                self.assertEqual(len(events), 5)
                self.assertTrue(all(row['eventAssignment']['confirmed'] for row in events))
                self.assertEqual([(row['eventRecipientId'], row['status']) for row in events
                                  if row['status'] != 'not_started'], [(recipient.pk, 'in_progress')])
                self.assertLessEqual(len(queries), 10)

    @override_settings(DEBUG=True, SLOW_REQUEST_THRESHOLD_MS=750)
    def test_slow_learner_list_reports_local_phase_times_without_learner_data(self):
        account = SimpleNamespace(role='admin', subject_type='staff', subject_id=15)
        request = RequestFactory().get('/', {'learnerId': 'synthetic-learner'})
        with patch('engagement_api.permissions.authenticate_request', return_value=account), \
                patch.object(feedback, 'run_sync'), \
                patch.object(feedback, 'perf_counter', side_effect=[0, .1, .8, .9, 1]), \
                self.assertLogs(feedback.logger, level='INFO') as captured:
            response = feedback.learner_forms(request)
        self.assertEqual(response.status_code, 200)
        self.assertEqual([record.getMessage() for record in captured.records], [
            'Slow learner feedback total_ms=1000 scope_ms=100 modules_ms=700 reviews_ms=100 list_ms=100',
        ])

    def test_recipients_can_open_the_first_source_in_one_read(self):
        rows = [{'sourceKey': 'review:1', 'sourceType': 'review'},
                {'sourceKey': 'review:2', 'sourceType': 'review'}]
        with patch('engagement_api.permissions.authenticate_request', return_value=SimpleNamespace(role='staff')), \
                patch('engagement_api.feedback._form_recipient_rows', return_value=rows), \
                patch('engagement_api.feedback._add_assignment_email_status'):
            factory = RequestFactory()
            first = feedback.form_recipients(factory.get('/', {'defaultSource': 'first'}), self.form.pk)
            full = feedback.form_recipients(factory.get('/'), self.form.pk)
        data = json.loads(first.content)
        self.assertEqual(data['selectedSource'], 'review:2')
        self.assertEqual(data['recipients'], [rows[1]])
        self.assertEqual(len(data['sources']), 2)
        self.assertEqual(json.loads(full.content)['recipients'], rows)

    def test_learner_review_assignments_by_current_coach_and_uk_assignment_day(self):
        from learner_api.models import EnrolmentUser, LearnerProfile, PlacementProgramme
        from .models import FeedbackAssignmentNotice, FeedbackReviewDelivery

        self.enterContext(transaction.atomic())
        self.addCleanup(transaction.set_rollback, True)
        PlacementProgramme.objects.get_or_create(pk="merge-report-programme", defaults={"name": "Design"})
        EnrolmentUser._base_manager.bulk_create([
            EnrolmentUser(programme_id='merge-report-programme', id=learner_id, username=f'Example {learner_id}', learner_type=kind,
                          coach_name='Example coach', coach_email='coach@example.test')
            for learner_id, kind in ((86001, 'apprenticeship'), (86002, 'commercial'))
        ])
        self.enterContext(patch('engagement_api.permissions.authenticate_request', return_value=SimpleNamespace(role='staff')))
        factory = RequestFactory()
        for index, form_type in enumerate(('post_mcm_review', 'post_progress_review')):
            with self.subTest(form_type=form_type):
                form = FeedbackForm.objects.create(title=form_type, form_type=form_type, created_by='Staff', status='published')
                deliveries = [
                    FeedbackReviewDelivery.objects.create(
                        form=form, source_review_id=index * 10 + number, learner_id=str(learner_id),
                        review_type=form_type, review_name=f'Review {number}',
                        completed_at=datetime(2026, 7, 30, 10, tzinfo=timezone.utc),
                    )
                    for number, learner_id in enumerate((86001, 86001, 86002), 1)
                ]
                FeedbackReviewDelivery.objects.filter(form=form).update(
                    assigned_at=datetime(2026, 7, 31, 23, 15, tzinfo=timezone.utc))
                FeedbackAssignmentNotice.objects.create(kind='review', source_id=deliveries[0].pk,
                                                        form_id=form.pk, subject_id=86001, state='sent')
                coach = 'email:coach@example.test'
                response = feedback.form_recipients(factory.get('/', {'groupBy': 'coach', 'coach': coach}), form.pk)
                self.assertEqual(response.status_code, 200)
                grouped = json.loads(response.content)
                self.assertEqual((grouped['totalLearners'], grouped['totalReviews']), (2, 3))
                self.assertEqual([item['reviewCount'] for item in grouped['learners']], [2, 1])
                reviews = [row for learner in grouped['learners'] for row in learner['reviews']]

                day = '2026-08-01'
                response = feedback.form_recipients(factory.get('/', {
                    'groupBy': 'day', 'period': 'custom', 'from': day, 'to': day, 'day': day, 'coach': coach,
                }), form.pk)
                self.assertEqual(response.status_code, 200)
                daily = json.loads(response.content)
                self.assertEqual(daily['days'], [{'date': day, 'learnerCount': 2, 'assignmentCount': 3}])
                for rows in (reviews, daily['assignments']):
                    self.assertCountEqual([row['key'] for row in rows], [f'review-{d.pk}' for d in deliveries])
                    sent = [row['sourceTitle'] for row in rows if row['assignmentEmail']['status'] == 'sent']
                    self.assertEqual(sent, ['Review 1'])
                    self.assertFalse(any('_assignmentEmailKey' in row for row in rows))

    def test_line_manager_assignments_keep_learner_groups_and_pinned_manager_per_review(self):
        from learner_api.models import EnrolmentUser, LearnerProfile, PlacementProgramme
        from .models import FeedbackAssignmentNotice, FeedbackEmployerReviewDelivery

        self.enterContext(transaction.atomic())
        self.addCleanup(transaction.set_rollback, True)
        PlacementProgramme.objects.get_or_create(pk="merge-report-programme", defaults={"name": "Design"})
        EnrolmentUser._base_manager.bulk_create([
            EnrolmentUser(programme_id='merge-report-programme', id=learner_id, username=f'Student {learner_id}', learner_type=kind,
                          coach_name='Current coach', coach_email='coach@example.test')
            for learner_id, kind in ((87001, 'apprenticeship'), (87002, 'commercial'))
        ])
        LearnerProfile._base_manager.bulk_create([
            LearnerProfile(enrolment_id=learner_id, programme_id='merge-report-programme',
                           learner_type=kind, email=f'learner-{learner_id}@example.test')
            for learner_id, kind in ((87001, 'apprenticeship'), (87002, 'commercial'))
        ])
        form_type = 'post_progress_review_employer'
        old = FeedbackForm.objects.create(title='Managers', form_type=form_type, is_current=False, created_by='Staff')
        form = FeedbackForm.objects.create(title='Managers', form_type=form_type, template_key=old.template_key,
                                           version=2, status='published', created_by='Staff')
        deliveries = [
            FeedbackEmployerReviewDelivery.objects.create(
                form=old if number == 1 else form, source_review_id=number, learner_id=learner_id,
                review_type='Progress review', review_name=f'Review {number}',
                completed_at=datetime(2026, 7, 20, number, tzinfo=timezone.utc),
                employer_id=manager_id, employer_name=name, employer_email=email,
                pending_reason='missing_employer_account' if manager_id is None else '',
            )
            for number, (learner_id, manager_id, name, email) in enumerate([
                ('87001', 9101, 'Original manager', 'original@example.test'),
                ('87001', None, 'New manager', ''),
                ('87002', 9101, 'Original manager', 'original@example.test'),
            ], 1)
        ]
        FeedbackEmployerReviewDelivery.objects.filter(form__in=[old, form]).update(
            assigned_at=datetime(2026, 7, 31, 23, 30, tzinfo=timezone.utc))
        FeedbackResponse.objects.create(form=old, employer_review_delivery=deliveries[0], status='completed')
        for subject_id, state in [(9101, 'sent'), (87001, 'failed')]:
            FeedbackAssignmentNotice.objects.create(kind='employer', source_id=deliveries[0].pk, form_id=old.pk,
                                                    subject_id=subject_id, state=state)
        self.enterContext(patch('engagement_api.permissions.authenticate_request', return_value=SimpleNamespace(role='staff')))
        day = '2026-08-01'
        coach = 'email:coach@example.test'

        def report(group, **params):
            request = RequestFactory().get('/', {
                'groupBy': group, 'coach': coach, 'day': day, 'period': 'custom', 'from': day, 'to': day, **params,
            })
            response = feedback.form_recipients(request, form.pk)
            self.assertEqual(response.status_code, 200)
            self.assertNotIn('_assignmentEmailKey', response.content.decode())
            return json.loads(response.content)

        grouped = report('coach', pageSize=1)
        self.assertEqual((grouped['totalLearners'], grouped['totalReviews'], grouped['totalCompleted']), (2, 3, 1))
        self.assertEqual(grouped['pages'], 2)
        learner, = grouped['learners']
        self.assertEqual((learner['learnerName'], learner['email'], learner['reviewCount']), ('Student 87001', '', 2))
        pending, sent = learner['reviews']
        self.assertEqual((pending['learnerName'], pending['responseStatus'], pending['pendingReason']),
                         ('New manager', 'pending_link', 'missing_employer_account'))
        self.assertEqual((sent['learnerName'], sent['email'], sent['formVersion'], sent['responseStatus']),
                         ('Original manager', 'original@example.test', 1, 'completed'))
        self.assertEqual(sent['assignmentEmail']['status'], 'sent')
        self.assertEqual(report('coach', pageSize=1, page=2)['learners'][0]['learnerId'], '87002')
        daily = report('day')
        self.assertEqual(daily['days'], [{'date': day, 'learnerCount': 2, 'assignmentCount': 3}])
        self.assertCountEqual([item for item in daily['assignments'] if item['learnerId'] == '87001'],
                              [dict(row, coachName='Current coach', coachEmail='coach@example.test')
                               for row in learner['reviews']])
        for search, expected in [('new manager', 1), ('ORIGINAL@', 2), ('student 87001', 2),
                                 ('review 3', 1), ('current coach', 3), ('Design', 3), ('absent', 0)]:
            self.assertEqual(report('coach', search=search)['totalReviews'], expected)
            self.assertEqual(report('day', search=search)['totalAssignments'], expected)

    def test_review_grouping_excludes_other_forms_and_non_staff(self):
        for group in ('coach', 'day'):
            request = RequestFactory().get('/', {'groupBy': group})
            with patch('engagement_api.permissions.authenticate_request', return_value=SimpleNamespace(role='staff')):
                for form_type in ('post_epa_review', 'post_lecture', 'general'):
                    form = FeedbackForm.objects.create(title=form_type, form_type=form_type, created_by='Staff')
                    self.assertEqual(feedback.form_recipients(request, form.pk).status_code, 400)
            for role in ('learner', 'employer'):
                with patch('engagement_api.permissions.authenticate_request', return_value=SimpleNamespace(role=role)):
                    for form_type in ('post_progress_review', 'post_progress_review_employer'):
                        form = FeedbackForm.objects.create(title='Review', form_type=form_type, created_by='Staff')
                        self.assertEqual(feedback.form_recipients(request, form.pk).status_code, 403)

    def test_ticket_list_includes_filter_choices_without_loading_charts(self):
        with patch('engagement_api.permissions.authenticate_request', return_value=SimpleNamespace(role='staff')):
            response = feedback.insights_dashboard(RequestFactory().get('/', {
                'classificationsOnly': '1', 'includeForms': '1', 'submittedTo': '2026-10-25',
            }))
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)['analytics']
        self.assertEqual(set(data), {'insights', 'forms', 'groups'})
        self.assertTrue(data['forms'])
        self.assertIn('g1', [row['id'] for row in data['groups']])
        self.assertEqual(data['insights']['classification']['neutral'], 1)

    def test_response_filter_can_include_older_versions_without_unrelated_forms(self):
        current = FeedbackForm.objects.get(template_key=self.form.template_key, version=2)
        self.add_response('current', [], form=current)
        other = FeedbackForm.objects.create(title='Different', form_type='general', created_by='Synthetic')
        self.add_response('unrelated', [], form=other)
        def form_ids(**params):
            response = feedback.responses_collection(RequestFactory().get('/', {'formId': current.pk, **params}))
            return {row['formId'] for row in json.loads(response.content)['responses']}
        with patch('engagement_api.permissions.authenticate_request', return_value=SimpleNamespace(role='staff')):
            self.assertEqual(form_ids(), {current.pk})
            self.assertEqual(form_ids(includeVersions='1'), {current.pk, self.form.pk})

    def test_compact_endpoint_keeps_validation_and_full_endpoint_keeps_existing_fields(self):
        with patch('engagement_api.permissions.authenticate_request', return_value=SimpleNamespace(role='staff')):
            for params in ({'classification': 'invalid'}, {'submittedFrom': 'invalid'}, {'formId': '-1'}):
                with self.subTest(params=params):
                    self.assertEqual(feedback.insights_dashboard(RequestFactory().get('/',
                        {**params, 'classificationsOnly': '1'})).status_code, 400)
            response = feedback.insights_dashboard(RequestFactory().get('/'))
        self.assertEqual(response.status_code, 200)
        self.assertTrue({'questionMetrics', 'overallScore', 'insights', 'coverage', 'groups', 'modules'}.issubset(
            json.loads(response.content)['analytics']))
