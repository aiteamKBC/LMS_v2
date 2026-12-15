"""Reproducible isolated response/performance fixtures for the offline browser.

Run only through scripts/test_studio_ai_no_db.py. No live learner data, provider,
database or configuration is used. Latencies are adapter CPU time, not DB time.
"""
import json
import statistics
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.db import connections
from django.http import JsonResponse
from .tests_intelligence import IntelligenceTests, canonical_fixture, MONTH
from .tests import toolset
from . import intelligence as subject


class IntelligenceEvidence(IntelligenceTests):
    # unittest discovers inherited tests too; keep this evidence runner separate
    # from the focused regression command.
    def test_record_synthetic_evidence(self):
        from learner_api import certificates, journal_sources
        context = toolset().context
        context['_weekProgress'] = dict(progress=25, completedActivities=1, totalActivities=4)
        profile = SimpleNamespace(pk=70, enrolment_id=7, coach_name='Synthetic Coach', coach_email='coach@example.invalid', lifecycle_status='active')
        canonical_data = canonical_fixture()
        def metrics(*args, **kwargs):
            self.assertTrue(journal_sources.enabled())
            return canonical_data
        with patch.object(subject.canonical, 'metrics', side_effect=metrics) as metrics_read, \
             patch.object(subject, 'resolve', return_value=context) as week_read, \
             patch.object(subject.Reader, 'source', SimpleNamespace(pk=7)), \
             patch('learner_api.identity.learner_profile_for_source', return_value=profile) as identity_read, \
             patch('learner_api.monthly_logs.scope', return_value=({'id': 7}, 'learner')), \
             patch('learner_api.monthly_logs.summary_data', return_value={'months': [MONTH]}) as monthly_read, \
             patch('learner_api.training_plan_dashboard.plan_reviews', return_value=[dict(title='Synthetic MCM', source='mcr', status='scheduled', scheduledDate='2026-12-20', scheduledTime='09:00')]) as meetings_read, \
             patch('learner_api.learning_plan.install_canonical_training_plan_module_ids', return_value=[{'moduleId':'M1'}]), \
             patch('learner_api.subject_origins.read_imported_courses', return_value={}), \
             patch('learner_api.dashboard_training.read_module_request', return_value=JsonResponse(dict(moduleId='M1',title='Synthetic module', done=4, activityCount=10, progress=40, actual=6.5))) as module_read, \
             patch.object(connections['enrolment'], 'cursor', return_value=MagicMock()), \
             patch.object(certificates, '_canonical_certificate_owner', return_value=70), \
             patch.object(certificates, '_published_template', return_value={}), \
             patch.object(certificates, '_template_dict', return_value={'minimumProgress': 75}), \
             patch.object(certificates, '_issued_certificate', return_value=None), \
             patch.object(certificates, '_module_eligibility', return_value=dict(eligible=False, trackableDone=1, trackableTotal=2, progressPercent=50, missing=["Complete all required activities in this week's Points."])) as certificate_read:
            scenarios = [
                ('hours', 'What are my actual and planned hours, target and variance?'),
                ('ksb', 'What is my KSB achievement?'),
                ('monthly', 'What are my monthly hours and Monthly Log status?'),
                ('coach', 'Who is my assigned coach?'),
                ('meetings', 'What is my MCM status?'),
                ('upcoming', 'What is my next coaching meeting?'),
                ('week', 'Which activities have I completed?'),
                ('next', 'What should I study next?'),
                ('module', 'What is my module completion?'),
                ('certificate', 'Am I eligible for my weekly certificate?'),
            ]
            readers = dict(metrics=metrics_read, selectedWeek=week_read, profile=identity_read,
                monthlyLogs=monthly_read, meetings=meetings_read, selectedModule=module_read, certificate=certificate_read)
            cases = []
            for kind in ('commercial', 'apprenticeship'):
                for name, prompt in scenarios:
                    samples = []
                    for _ in range(20):
                        for read in readers.values(): read.reset_mock()
                        events = self.reply(prompt, kind, selection={'moduleId': 'M1', 'weekId': 'slot:M1:2'})
                        samples.append(events[-1]['metrics']['completionMs'])
                    cases.append(dict(kind=kind, scenario=name, prompt=prompt, events=events,
                        medianMs=round(statistics.median(samples), 3), maxMs=max(samples),
                        serviceCalls={key: read.call_count for key, read in readers.items() if read.call_count}))
                    self.assertEqual(events[-1]['metrics']['providerRequests'], 0)
            result = dict(mode='Isolated synthetic canonical-service fixtures; real adapter/rendering, mocked I/O',
                databaseQueries=0, providerRequests=0, billedTokens=0, runsPerScenario=20,
                limitation='No database or network is reachable. Query counts are zero because services are mocked; database query budgets and production latency remain unmeasured.',
                canonicalMetrics=canonical_data, canonicalMonthly=MONTH, cases=cases)
            output = Path(__file__).resolve().parents[3] / 'docs/frontend-features/studio-ai/learner-intelligence'
            output.mkdir(parents=True, exist_ok=True)
            (output / 'synthetic-evidence.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
            self.provider.assert_not_called()
