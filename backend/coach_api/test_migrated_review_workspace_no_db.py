"""Review workspace regression checks with no database or external services."""
import json
from contextlib import nullcontext
from inspect import unwrap
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.request import Request

from django.http import JsonResponse
from django.test import RequestFactory, SimpleTestCase

from .graph_read_budget import graph_read_budget, remaining_graph_read_budget
from .graph_transport import read_graph_response
from .migrated_completion_views import migrated_review_submit
from .migrated_intelligence_views import _check_writable
from .migrated_previous import _previous_source_types, previous_review


class SubmittedSessionCheckTests(SimpleTestCase):
    def test_submitted_review_can_refresh_evidence_but_not_generate_answers(self):
        definition = {'migratedForm': True, 'readOnly': True, 'previewOnly': False,
                      'instance': {'status': 'completed'}, 'templateSync': {'status': 'frozen'}}
        overlay = SimpleNamespace(status='completed')
        record = SimpleNamespace(status='completed')
        with patch('coach_api.migrated_intelligence_views.binding_state', return_value={'status': 'no-binding'}):
            self.assertIsNone(_check_writable(overlay, record, definition,
                                               allow_submitted_evidence=True))
            denied = _check_writable(overlay, record, definition)
            self.assertEqual(denied.status_code, 409)
            record.status = 'scheduled'
            self.assertIsNone(_check_writable(overlay, record, definition,
                                               allow_submitted_evidence=True))
            record.status = 'cancelled'
            mismatch = _check_writable(overlay, record, definition,
                                       allow_submitted_evidence=True)
            self.assertEqual(json.loads(mismatch.content)['code'], 'BOOKING_CONFLICT')

    def test_awaiting_signatures_remains_scoped_to_its_owned_form(self):
        overlay = SimpleNamespace(status='awaiting-signature')
        record = SimpleNamespace(status='awaiting-signature')
        definition = {'migratedForm': True, 'readOnly': True, 'previewOnly': False,
                      'instance': {'status': 'awaiting-signature'}}
        with patch('coach_api.migrated_intelligence_views.binding_state', return_value={'status': 'no-binding'}):
            self.assertIsNone(_check_writable(overlay, record, definition,
                                               allow_submitted_evidence=True))
            definition['previewOnly'] = True
            self.assertEqual(_check_writable(overlay, record, definition,
                                              allow_submitted_evidence=True).status_code, 409)


class PreviousReviewReadTests(SimpleTestCase):
    def test_progress_review_follow_up_includes_skills_radar_variants(self):
        self.assertEqual(set(_previous_source_types('PR')),
                         set(_previous_source_types('PR_SKILLS_RADAR')))
        self.assertIn('progress review (+ skills radar)', _previous_source_types('PR'))
        self.assertNotIn('monthly coaching meeting', _previous_source_types('PR'))

    def test_imported_form_reads_do_not_prefetch_dashboard_evidence(self):
        from .views import _imported_review_definition

        with patch('coach_api.views.fetch_caseload_timetable_profiles', return_value=[]) as timetable, \
                patch('coach_api.views.fetch_caseload_dashboard_profiles') as dashboard:
            self.assertIsNone(_imported_review_definition('coach@example.invalid',
                                                            'imported-review:synthetic'))
        timetable.assert_called_once_with('coach@example.invalid')
        dashboard.assert_not_called()

    def test_previous_uses_the_lean_caseload_reader(self):
        with patch('coach_api.views.fetch_caseload_timetable_profiles', return_value=[]) as timetable, \
                patch('coach_api.views.fetch_caseload_dashboard_profiles') as dashboard, \
                patch('coach_api.views._imported_review_definition', return_value=None):
            response = previous_review('Coach@Example.invalid', 'imported-review:synthetic')
        self.assertEqual(response.status_code, 404)
        timetable.assert_called_once_with('coach@example.invalid')
        dashboard.assert_not_called()


class DirectSubmitTests(SimpleTestCase):
    def test_submit_saves_supplied_answers_without_a_prior_draft_request(self):
        answers = {'summary': 'Synthetic review answer'}
        request = RequestFactory().post('/coach_api/migrated-reviews/imported-review:synthetic/submit',
                                        data=json.dumps({'answers': answers, 'answerVersion': 'v1'}),
                                        content_type='application/json')
        overlay = SimpleNamespace(save=Mock(), template_snapshot={
            'templateSource': {'family': 'PSP'}, 'sections': [],
        })
        definition = {'migratedForm': True, 'readOnly': False}
        with patch('coach_api.migrated_completion_views._coach_review',
                   return_value=('coach@example.invalid', definition)), \
                patch('coach_api.migrated_completion_views._locked_overlay', return_value=overlay), \
                patch('coach_api.migrated_completion_views.transaction.atomic', side_effect=nullcontext), \
                patch('coach_api.migrated_completion_views.check_answer_version') as version, \
                patch('coach_api.migrated_completion_views.synchronize_definition_locked', return_value=False), \
                patch('coach_api.migrated_completion_views.active_answers',
                      side_effect=AssertionError('Direct submit must use its supplied answers')), \
                patch('coach_api.migrated_completion_views.record_answer_edit') as audit, \
                patch('coach_api.migrated_completion_views.submit') as submit, \
                patch('coach_api.migrated_completion_views._mirror_status') as mirror, \
                patch('coach_api.migrated_completion_views._response',
                      return_value=JsonResponse({'ok': True})):
            response = unwrap(migrated_review_submit)(request, 'imported-review:synthetic')
        self.assertEqual(response.status_code, 200)
        version.assert_called_once_with(overlay, {'answers': answers, 'answerVersion': 'v1'})
        audit.assert_called_once()
        submit.assert_called_once_with(overlay, answers)
        mirror.assert_called_once_with(overlay)

    def test_submit_persists_imported_pr_planning_after_verifying_previous_review(self):
        target = {'id': 'goal-1', 'focus': 'Finish module', 'evidence': 'Portfolio entry',
                  'dueAt': '2026-06-15T09:00:00Z'}
        planning = {'targets': [target], 'previousOutcomes': {
            'previousInstanceId': 'imported-review:prior', 'statuses': {'old-goal': 'achieved'},
        }}
        request = RequestFactory().post('/coach_api/migrated-reviews/imported-review:current/submit',
            data=json.dumps({'answers': {'agreed': 'Finish module'}, 'answerVersion': 'v1',
                             'reviewPlanning': planning}), content_type='application/json')
        overlay = SimpleNamespace(event_key='imported-review:current', save=Mock(),
            meeting_intelligence={'summaryStatus': 'ready'}, template_snapshot={
                'templateSource': {'family': 'PR'}, 'sections': [{'fields': [{
                    'key': 'agreed', 'title': 'Agreed progress targets & actions from this review.',
                }]}],
            })
        previous = JsonResponse({'available': True, 'instance': {'id': 'imported-review:prior'},
                                 'planningTargets': [{'id': 'old-goal', 'focus': 'Prior target',
                                                     'evidence': '', 'dueAt': None}]})
        with patch('coach_api.migrated_completion_views._coach_review',
                   return_value=('coach@example.invalid', {'migratedForm': True, 'readOnly': False})), \
                patch('coach_api.migrated_completion_views._locked_overlay', return_value=overlay), \
                patch('coach_api.migrated_completion_views.transaction.atomic', side_effect=nullcontext), \
                patch('coach_api.migrated_completion_views.check_answer_version'), \
                patch('coach_api.migrated_completion_views.synchronize_definition_locked', return_value=False), \
                patch('coach_api.migrated_completion_views.record_answer_edit'), \
                patch('coach_api.migrated_completion_views.submit') as submit, \
                patch('coach_api.migrated_completion_views._mirror_status'), \
                patch('coach_api.migrated_completion_views._response', return_value=JsonResponse({'ok': True})), \
                patch('coach_api.migrated_previous.previous_review', return_value=previous):
            response = unwrap(migrated_review_submit)(request, 'imported-review:current')
        self.assertEqual(response.status_code, 200)
        submit.assert_called_once()
        self.assertEqual(overlay.meeting_intelligence['summaryStatus'], 'ready')
        self.assertEqual(overlay.meeting_intelligence['reviewPlanning']['previous']['statuses'],
                         {'old-goal': 'achieved'})


class ImportedGraphBudgetTests(SimpleTestCase):
    def test_retry_stops_at_the_shared_deadline(self):
        current = [0.0]
        timeouts = []

        def delayed_request(_request, *, timeout):
            timeouts.append(timeout)
            current[0] = 1.1
            raise TimeoutError('Synthetic timeout')

        with self.assertRaises(TimeoutError):
            read_graph_response(Request('https://graph.example.invalid/users/synthetic'),
                                opener=delayed_request, sleep=lambda _seconds: None,
                                clock=lambda: current[0], jitter=lambda: 0,
                                max_elapsed=1)
        self.assertEqual(timeouts, [1])

    def test_graph_calls_share_a_request_budget_and_reset_it_afterward(self):
        from .views import microsoft_graph_request

        with patch('curriculum_api.teams_original_calendar.current_calendar', return_value=None), \
                patch('coach_api.views.get_graph_settings', return_value={'base_url': 'https://graph.example.invalid'}), \
                patch('coach_api.views.microsoft_graph_token', return_value='synthetic-token'), \
                patch('coach_api.graph_transport.read_graph_response', return_value=b'{}') as transport:
            with graph_read_budget(2):
                self.assertEqual(microsoft_graph_request('GET', 'users/synthetic'), {})
                self.assertGreater(remaining_graph_read_budget(), 0)
            self.assertIsNone(remaining_graph_read_budget())
        self.assertLessEqual(transport.call_args.kwargs['max_elapsed'], 2)
        self.assertLessEqual(transport.call_args.kwargs['timeout'], 2)
