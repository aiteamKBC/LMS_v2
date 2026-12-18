"""Dummy Review requests: Graph/AI/storage doubles, real summary orchestration.

These checks assume a transcript has been published by Microsoft. They cannot
establish when Teams publishes a transcript after Stop Recording. No meeting,
database, paid AI service, or real learner is used.
"""
from contextlib import nullcontext
from copy import deepcopy
from datetime import date, datetime, time, timezone
from inspect import unwrap
import json
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.test import RequestFactory, SimpleTestCase, override_settings

from . import migrated_intelligence_views as intelligence
from .models import CoachCalendarEvent
from .views import coach_meeting_transcript_text
from .meeting_summary_context import build_review_context


NOW = datetime(2026, 12, 2, 10, 30, tzinfo=timezone.utc)
VTT = ('WEBVTT\n\n00:00:01.000 --> 00:00:04.000\n'
       '<v Learner>I will upload two examples by Friday.</v>\n\n'
       '00:00:05.000 --> 00:00:08.000\n'
       '<v Coach>I will review the examples and provide feedback.</v>\n')
SUMMARY = {
    'title': 'Synthetic progress review',
    'overview': 'The learner agreed to upload two examples for coach feedback.',
    'keyPoints': ['Two examples are needed.'],
    'actions': [{'title': 'Upload two examples', 'owner': 'Learner',
                 'dueDate': '2026-12-04', 'status': 'pending'}],
    'nextSteps': ['Coach to review the examples.'], 'support': [],
}


@override_settings(TIME_ZONE='Europe/London')
class LiveReviewSummaryTests(SimpleTestCase):
    def setUp(self):
        self.enterContext(patch('socket.socket', side_effect=AssertionError('Live network forbidden')))
        self.enterContext(patch('django.utils.timezone.now', return_value=NOW))
        self.record = CoachCalendarEvent(
            pk=901, event_key='imported-review:dummy', learner_profile_id=902,
            owner_email='coach@example.invalid', owner_name='Dummy Coach',
            learner_email='learner@example.invalid', learner_name='Dummy Learner',
            event_type='progress-review', status='in-progress',
            graph_event_id='dummy-event', graph_organizer_email='coach@example.invalid',
            meeting_link='https://teams.example.invalid/dummy', sync_state='synced',
            scheduled_date=date(2026, 12, 2), scheduled_time=time(10), duration_minutes=60,
        )
        template = {'templateSource': {'family': 'PR'}, 'sections': [{
            'key': 'review', 'title': 'Review', 'fields': [{
                'key': 'summary', 'title': 'Meeting Summary', 'aptemType': 13,
                'semanticKey': 'meeting_summary', 'mandatory': True,
            }],
        }]}
        self.overlay = SimpleNamespace(
            pk=903, event_key=self.record.event_key, learner_profile_id=902, source_review_id=904,
            owner_email=self.record.owner_email, status='in-progress', completed_at=None,
            template_snapshot=template, answers={}, meeting_intelligence={},
            updated_at=NOW, save=Mock(), migrated_signatures=Mock(),
        )
        self.overlay.migrated_signatures.exists.return_value = False
        self.definition = {'migratedForm': True, 'readOnly': False,
                           'instance': {'status': 'in-progress'}}
        self.saved = {'artifacts': [], 'attendanceReports': [], 'storage': {'stored': True}}
        self.published = False
        self.metadata_only = False
        self.transcript_timeout = False
        self.attendance_timeout = False
        self.provider_meeting = 'dummy-meeting'
        self.base = 'users/dummy-owner/onlineMeetings/dummy-meeting'

        # Replace persistence/identity boundaries. Selection, state, generation
        # leases, answer binding and the actual JSON response remain production code.
        self.enterContext(patch.object(intelligence, '_association',
                                      return_value=(self.overlay, self.record, self.definition)))
        self.enterContext(patch.object(intelligence.transaction, 'atomic', side_effect=nullcontext))
        self.enterContext(patch.object(intelligence, 'release'))
        self.enterContext(patch('coach_api.actual_session_resolution.review_meeting_target',
                               side_effect=self.resolve_target))
        self.enterContext(patch('coach_api.review_sources.booking_for_overlay', return_value=self.record))
        self.enterContext(patch('coach_api.review_rescheduling.previous_bookings', return_value=[]))
        self.enterContext(patch('coach_api.review_attendance_links.saved_links', return_value=[]))
        self.enterContext(patch('coach_api.views.coach_meeting_record_learner', return_value=None))
        self.enterContext(patch('coach_api.views.has_graph_credentials', return_value=True))
        self.enterContext(patch('coach_api.views.get_graph_settings',
                               return_value={'base_url': 'https://graph.example.invalid/v1.0'}))
        self.graph = self.enterContext(patch('coach_api.views.microsoft_graph_request', side_effect=self.graph_read))
        self.content = self.enterContext(patch('coach_api.views.fetch_coach_meeting_transcript_content',
                                              side_effect=self.read_content))
        self.enterContext(patch('coach_api.views.stored_coach_meeting_snapshot',
                               side_effect=lambda _record: deepcopy(self.saved)))
        self.persist = self.enterContext(patch('coach_api.views.persist_coach_meeting_snapshots',
                                              side_effect=self.save_snapshot))
        self.enterContext(patch('coach_api.views.stored_coach_meeting_transcript_for_summary',
                               side_effect=self.saved_transcript))
        self.ai = self.enterContext(patch('coach_api.views.openai_meeting_summary',
                                         return_value=(deepcopy(SUMMARY), 'dummy-model')))

    def resolve_target(self, record, *, identity_out):
        self.assertIs(record, self.record)
        identity_out['target'] = SimpleNamespace(online_meeting_id='dummy-meeting')
        return self.base, None

    def graph_read(self, method, path, **kwargs):
        self.assertEqual(method, 'GET')
        self.assertFalse(kwargs.get('payload'))
        if path == self.base + '/attendanceReports':
            if self.attendance_timeout:
                raise TimeoutError('Synthetic attendance timeout')
            return {'value': []}  # The call is still open: no final attendance report.
        if path == self.base + '/recordings':
            return {'value': []}
        if path == self.base + '/transcripts':
            if self.transcript_timeout:
                raise TimeoutError('Synthetic transcript timeout')
            return {'value': [{
                'id': 'dummy-transcript', 'meetingId': self.provider_meeting,
                'callId': 'dummy-call', 'createdDateTime': '2026-12-02T10:00:00Z',
                'endDateTime': '2026-12-02T10:25:00Z',
            }] if self.published else []}
        raise AssertionError('Unexpected Graph request')

    def read_content(self, base, artifact_id, **kwargs):
        self.assertEqual((base, artifact_id), (self.base, 'dummy-transcript'))
        if self.metadata_only:
            return {'transcript_fetch_error': 'Synthetic transcript content is not available yet.'}
        return {'transcript_vtt': VTT, 'transcript_text': coach_meeting_transcript_text(VTT),
                'transcript_content_type': 'text/vtt', 'transcript_fetch_error': '',
                'transcript_fetched_at': NOW.isoformat()}

    def save_snapshot(self, record, *, artifacts, attendance_reports, attendance_tracker, imported_refresh):
        self.assertIs(record, self.record)
        rows = {row['graph_artifact_id']: row for row in self.saved['artifacts']}
        rows.update({row['graph_artifact_id']: deepcopy(row) for row in artifacts})
        self.saved = {**deepcopy(imported_refresh['snapshot']), 'artifacts': list(rows.values()),
                      'attendanceReports': deepcopy(attendance_reports),
                      'attendanceTracker': deepcopy(attendance_tracker), 'storage': {'stored': True}}
        return self.saved['storage']

    def saved_transcript(self, record, *, artifact_ids=None):
        rows = [row for row in self.saved['artifacts'] if row.get('transcript_text')
                and (artifact_ids is None or row['graph_artifact_id'] in artifact_ids)]
        if not rows:
            return None
        rows.sort(key=lambda row: row['graph_artifact_id'])
        return {'artifactId': ','.join(row['graph_artifact_id'] for row in rows),
                'text': '\n'.join(row['transcript_text'] for row in rows)}

    def check(self, *, generate=False, answers=None):
        request = RequestFactory().post('/dummy/check-session',
            data=json.dumps({'generateSummary': generate, **({'reviewAnswers': answers} if answers is not None else {})}), content_type='application/json')
        response = unwrap(intelligence.migrated_review_check_session)(request, self.record.event_key)
        return response.status_code, json.loads(response.content)

    def assert_ready_during_call(self, payload):
        self.assertEqual(payload['intelligence']['summaryStatus'], 'ready')
        self.assertEqual(payload['intelligence']['meetingEndStatus'], 'pending')
        self.assertTrue(payload['summaryBinding']['provisional'])
        self.assertIn('two examples', payload['reviewAnswers']['summary'])
        self.assertEqual(self.overlay.status, 'in-progress')
        self.assertIsNone(self.overlay.completed_at)
        self.assertLess(NOW, intelligence._meeting_end(self.record))

    def test_check_session_fetches_published_text_but_does_not_generate_by_default(self):
        self.published = True
        status, payload = self.check()
        self.assertEqual(status, 200)
        self.assertEqual(payload['intelligence']['transcriptStatus'], 'available')
        self.assertEqual(payload['intelligence']['meetingEndStatus'], 'pending')
        self.assertEqual(payload['reviewAnswers'], {})
        self.ai.assert_not_called()

    def test_published_text_generates_summary_before_call_end_without_attendance(self):
        self.published = True
        status, payload = self.check(generate=True)
        self.assertEqual(status, 200)
        self.assert_ready_during_call(payload)
        self.assertEqual(payload['intelligence']['attendanceStatus'], 'pending')
        # Generation now forwards optional form context without requiring answers.
        self.ai.assert_called_once_with(self.record, coach_meeting_transcript_text(VTT),
                                        review_context=build_review_context(self.definition))

    def test_current_form_answers_reach_ai_without_being_saved_and_changed_context_regenerates(self):
        self.published = True
        self.definition['sections'] = [{'fields': [{'id': 'progress', 'title': 'What improved?',
            'fieldType': 'text_multiline', 'answer': 'Saved answer'}]}]
        status, _ = self.check(generate=True, answers={'progress': 'Current draft'})
        self.assertEqual(status, 200)
        self.assertEqual(self.ai.call_args.kwargs['review_context']['questions'][0]['answer'], 'Current draft')
        self.assertNotIn('progress', self.overlay.answers)
        self.ai.reset_mock()
        self.check(generate=True, answers={'progress': 'Current draft'})
        self.ai.assert_not_called()
        self.check(generate=True, answers={'progress': 'Changed draft'})
        self.ai.assert_called_once()
        self.assertEqual(self.ai.call_args.kwargs['review_context']['questions'][0]['answer'], 'Changed draft')

    def test_context_change_does_not_replace_a_coach_edited_teams_recap(self):
        self.published = True
        self.assertEqual(self.check(generate=True)[0], 200)
        self.overlay.meeting_intelligence.update(summaryStatus='edited', summary={
            **deepcopy(SUMMARY), 'overview': 'The coach edited this recap.'})
        self.definition['sections'] = [{'fields': [{'id': 'progress', 'title': 'What improved?',
            'fieldType': 'text_multiline', 'answer': 'Saved answer'}]}]
        self.ai.reset_mock()
        self.graph.reset_mock()
        status, _ = self.check(generate=True, answers={'progress': 'Changed draft'})
        self.assertEqual(status, 200)
        self.assertEqual(self.overlay.meeting_intelligence['summary']['overview'], 'The coach edited this recap.')
        self.assertEqual(self.overlay.meeting_intelligence['summaryStatus'], 'edited')
        self.ai.assert_not_called()
        self.graph.assert_not_called()

    def test_previous_targets_and_recorded_outcomes_reach_ai_without_rewriting_history(self):
        self.published = True
        self.definition['reviewPlanning'] = {'previousTargets': [{'id': 'old', 'focus': 'Compare work examples'}],
                                             'previousOutcomes': {'old': 'partial'}}
        before = deepcopy(self.definition['reviewPlanning'])
        self.assertEqual(self.check(generate=True)[0], 200)
        self.assertEqual(self.ai.call_args.kwargs['review_context']['previousTargets'][0]['outcome'], 'Partly achieved')
        self.assertEqual(self.definition['reviewPlanning'], before)

    def test_pending_then_published_transcript_recovers_while_call_remains_open(self):
        status, payload = self.check(generate=True)
        self.assertEqual(status, 200)
        self.assertEqual(payload['intelligence']['transcriptStatus'], 'pending')
        self.assertEqual(payload['summaryBinding']['generationStatus'], 'unavailable')
        self.assertEqual(self.overlay.answers, {})
        self.ai.assert_not_called()
        self.published = True  # Simulates publication; does not assert Teams timing.
        status, payload = self.check(generate=True)
        self.assertEqual(status, 200)
        self.assert_ready_during_call(payload)

    def test_metadata_without_readable_content_does_not_invent_summary(self):
        self.published = self.metadata_only = True
        status, payload = self.check(generate=True)
        self.assertEqual(status, 207)
        self.assertEqual(payload['intelligence']['transcriptStatus'], 'incomplete')
        self.assertEqual(payload['summaryBinding']['generationStatus'], 'unavailable')
        self.assertEqual(self.overlay.answers, {})
        self.ai.assert_not_called()

    def test_transcript_timeout_is_partial_failure_and_retry_recovers(self):
        self.transcript_timeout = True
        status, payload = self.check(generate=True)
        self.assertEqual(status, 207)
        self.assertTrue(payload['partial'])
        self.assertIn('TRANSCRIPT_FETCH_FAILED', payload['intelligence']['errorCodes'])
        self.ai.assert_not_called()
        self.transcript_timeout = False
        self.published = True
        status, payload = self.check(generate=True)
        self.assertEqual(status, 200)
        self.assert_ready_during_call(payload)

    def test_attendance_timeout_does_not_block_available_transcript_summary(self):
        self.published = self.attendance_timeout = True
        status, payload = self.check(generate=True)
        self.assertEqual(status, 207)
        self.assert_ready_during_call(payload)
        self.assertEqual(payload['intelligence']['attendanceStatus'], 'fetch-failed')

    def test_other_meeting_transcript_is_not_downloaded_or_summarised(self):
        self.published = True
        self.provider_meeting = 'different-meeting'
        status, payload = self.check(generate=True)
        self.assertEqual(status, 207)
        self.assertEqual(payload['summaryBinding']['generationStatus'], 'unavailable')
        self.content.assert_not_called()
        self.ai.assert_not_called()
        self.assertEqual(self.overlay.answers, {})

    def test_saved_coach_answer_is_preserved_when_new_summary_is_generated(self):
        self.published = True
        self.overlay.answers = {'summary': 'Coach reviewed wording.'}
        status, payload = self.check(generate=True)
        self.assertEqual(status, 200)
        self.assertEqual(payload['reviewAnswers']['summary'], 'Coach reviewed wording.')
        self.assertTrue(payload['summaryBinding']['replacementAvailable'])
        self.assertIn('two examples', payload['summaryBinding']['suggestionText'])

    def test_ai_failure_is_visible_and_retry_reuses_saved_transcript(self):
        self.published = True
        self.ai.side_effect = RuntimeError('The AI service returned an invalid meeting summary.')
        status, payload = self.check(generate=True)
        self.assertEqual(status, 200)
        self.assertTrue(payload['partial'])
        self.assertEqual(payload['summaryBinding']['generationStatus'], 'failed')
        self.assertEqual(payload['summaryBinding']['generationError']['code'], 'AI_SUMMARY_INVALID_OUTPUT')
        self.assertEqual(self.overlay.answers, {})
        self.ai.side_effect = None
        self.graph.reset_mock()
        status, payload = self.check(generate=True)
        self.assertEqual(status, 200)
        self.assert_ready_during_call(payload)
        self.graph.assert_not_called()

    def test_opted_in_signed_pr_generates_suggestion_without_changing_answers_or_completing(self):
        from .progress_review_completion import begin_signing, summary_addendum
        self.overlay.status = self.record.status = 'awaiting-signature'
        self.definition.update(readOnly=True, instance={'status': 'awaiting-signature'})
        self.overlay.signature_requirements = {'advisor': True, 'participant': True, 'employer': True}
        begin_signing(self.overlay)
        self.published = True
        status, payload = self.check(generate=True)
        self.assertEqual(status, 200)
        self.assertIn('two examples', payload['summaryBinding']['suggestionText'])
        self.assertEqual(self.overlay.answers, {})
        self.assertIsNone(summary_addendum(self.overlay))
        self.assertEqual(self.overlay.status, 'awaiting-signature')
        self.assertIsNone(self.overlay.completed_at)

    def test_submitted_answers_cannot_be_regenerated(self):
        for stage in ('awaiting-signature', 'completed'):
            with self.subTest(stage=stage):
                self.overlay.status = self.record.status = stage
                self.overlay.answers = {'summary': 'Signed wording.'}
                status, _payload = self.check(generate=True)
                self.assertEqual(status, 409)
                self.assertEqual(self.overlay.answers, {'summary': 'Signed wording.'})
        self.graph.assert_not_called()
        self.ai.assert_not_called()
