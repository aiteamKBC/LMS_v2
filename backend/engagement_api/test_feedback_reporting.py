"""Compact reporting parity on synthetic, isolated in-memory records."""
from datetime import datetime
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from django.apps import apps
from django.db import connection
from django.test import RequestFactory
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
