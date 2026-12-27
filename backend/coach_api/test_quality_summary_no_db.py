"""Review-linked Quality transcripts: no live services or databases."""
from contextlib import nullcontext
from copy import deepcopy
from datetime import date, datetime, time, timezone
from inspect import unwrap
import json
from types import SimpleNamespace
from unittest.mock import patch

from django.http import JsonResponse
from django.test import RequestFactory, SimpleTestCase, override_settings

from . import migrated_quality_summary as endpoint, review_quality_transcripts as source
from . import migrated_summary_upload as upload, migrated_summary_generation as generation
from . import migrated_completion as lifecycle
from .progress_review_completion import summary_addendum
from .test_progress_review_completion_no_db import review

NOW = datetime(2026, 12, 8, 13, tzinfo=timezone.utc)
TEXT = 'Coach: Review the evidence.\nLearner: I will upload the examples.'


def job():
    context = {'owner': 'coach@example.invalid', 'event': 'event-1',
               'start': '2026-12-08T12:00:00+00:00', 'end': '2026-12-08T13:00:00+00:00'}
    return SimpleNamespace(pk='evidence:synthetic', kind='evidence', owner_email=context['owner'],
        last_success_at=NOW, context=context, result={'event': {'id': 'event-1',
            'start': {'dateTime': '2026-12-08T12:00:00', 'timeZone': 'UTC'},
            'end': {'dateTime': '2026-12-08T13:00:00', 'timeZone': 'UTC'},
            'attendees': [{'emailAddress': {'address': 'Learner@Example.Invalid'}}]}})


@override_settings(TIME_ZONE='Europe/London')
class QualityTranscriptAssociationTests(SimpleTestCase):
    def setUp(self):
        self.overlay = review()
        self.job = job()
        self.overlay.meeting_intelligence['qualityMeeting'] = deepcopy(source.meeting_binding(self.overlay, self.job))
        self.enterContext(patch('socket.socket.connect', side_effect=AssertionError('No live services')))
        profiles = self.enterContext(patch.object(source.LearnerProfile.objects, 'filter'))
        profiles.return_value.only.return_value.first.return_value = SimpleNamespace(
            email='learner@example.invalid', coach_email=self.overlay.owner_email)
        self.booking = self.enterContext(patch.object(source, 'booking_for_overlay', return_value=None))
        self.jobs = self.enterContext(patch.object(source.CoachingRecordingJob.objects, 'filter'))
        self.jobs.return_value.first.return_value = self.job
        self.bunny = self.enterContext(patch.object(source, 'saved_transcript', return_value={'content': TEXT}))
        self.local = self.enterContext(patch.object(source, 'local_transcript'))
        self.cache = self.enterContext(patch.object(source, 'cached_microsoft_transcript'))

    def booked(self):
        self.booking.return_value = SimpleNamespace(owner_email=self.overlay.owner_email, event_type='progress-review',
            sync_state='synced', status='in-progress', graph_event_id='event-1',
            scheduled_date=date(2026, 12, 8), scheduled_time=time(12), duration_minutes=60)

    def test_saved_association_reads_only_its_exact_source_without_calendar(self):
        text, proof = source.linked_transcript(self.overlay)
        self.assertEqual(text, TEXT)
        self.assertEqual(proof['qualityMeeting']['context'], self.job.context)
        self.jobs.assert_called_once_with(pk=self.job.pk, kind='evidence', owner_email__iexact=self.overlay.owner_email)
        self.local.assert_not_called()
        self.cache.assert_not_called()
        self.overlay.save.assert_not_called()

    def test_foreign_owner_learner_cancelled_or_changed_occurrence_are_rejected(self):
        changes = [lambda row: setattr(row, 'owner_email', 'other@example.invalid'),
            lambda row: row.result['event'].update(attendees=[]),
            lambda row: row.result['event'].update(isCancelled=True),
            lambda row: row.result['event'].update(id='another-meeting'),
            lambda row: setattr(row, 'last_success_at', None)]
        for change in changes:
            current = job(); change(current)
            self.jobs.return_value.first.return_value = current
            with self.assertRaises(ValueError):
                source.linked_transcript(self.overlay)
        self.bunny.assert_not_called()

    def test_binding_cannot_be_copied_to_another_review_or_learner(self):
        for key in ('learner_id', 'source_review_id', 'event_key', 'owner_email'):
            other = deepcopy(self.overlay)
            setattr(other, key, 999 if key.endswith('_id') else 'different')
            with self.assertRaises(ValueError):
                source.linked_transcript(other)
        self.bunny.assert_not_called()

    def test_missing_saved_text_does_not_start_discovery(self):
        self.bunny.return_value = self.local.return_value = self.cache.return_value = None
        with self.assertRaisesRegex(ValueError, 'No saved transcript'):
            source.linked_transcript(self.overlay)

    def test_edited_transcript_or_removed_link_invalidates_suggestion(self):
        _, proof = source.linked_transcript(self.overlay)
        self.assertTrue(source.verify_suggestion(self.overlay, proof))
        self.bunny.return_value = {'content': 'Changed transcript'}
        self.assertFalse(source.verify_suggestion(self.overlay, proof))
        self.overlay.meeting_intelligence = {}
        with self.assertRaises(ValueError):
            source.verify_suggestion(self.overlay, proof)

    def test_unlinked_review_never_searches_by_learner_or_date(self):
        self.overlay.meeting_intelligence = {}
        with self.assertRaisesRegex(ValueError, 'No verified Teams meeting'):
            source.linked_transcript(self.overlay)
        self.jobs.assert_not_called()
        self.bunny.assert_not_called()

    def test_booked_occurrence_resolves_without_a_picker_or_write(self):
        self.overlay.meeting_intelligence = {}
        self.booked()
        query = self.jobs.return_value.only.return_value
        query.__getitem__.return_value = [self.job]
        result = source.linked_transcript(self.overlay)
        self.assertEqual(result[0], TEXT)
        self.jobs.assert_called_once_with(kind='evidence', owner_email__iexact=self.overlay.owner_email,
                                           context=self.job.context)
        query.__getitem__.assert_called_once_with(slice(None, 2, None))
        self.overlay.save.assert_not_called()

    def test_dst_bounds_use_business_timezone_and_exact_event(self):
        self.overlay.meeting_intelligence = {}
        self.booked()
        self.booking.return_value.scheduled_date = date(2026, 7, 1)
        self.jobs.return_value.only.return_value.__getitem__.return_value = []
        self.assertIsNone(source.linked_transcript(self.overlay))
        self.assertEqual(self.jobs.call_args.kwargs['context'], {
            'owner': self.overlay.owner_email, 'event': 'event-1',
            'start': '2026-07-01T11:00:00+00:00', 'end': '2026-07-01T12:00:00+00:00'})

    def test_reschedule_conflicting_booking_or_duplicate_sources_fail_closed(self):
        self.booked()
        self.booking.return_value.graph_event_id = 'different-meeting'
        with self.assertRaises(ValueError):
            source.linked_transcript(self.overlay)
        self.booking.return_value.graph_event_id = 'event-1'
        self.booking.return_value.sync_state = 'cancelled'
        with self.assertRaises(ValueError):
            source.linked_transcript(self.overlay)
        self.booking.return_value.sync_state = 'synced'
        self.overlay.meeting_intelligence = {}
        self.jobs.return_value.only.return_value.__getitem__.return_value = [self.job, self.job]
        with self.assertRaisesRegex(ValueError, 'More than one'):
            source.linked_transcript(self.overlay)
        self.bunny.assert_not_called()

    def test_historical_actual_session_remains_on_existing_teams_path(self):
        self.booked()
        self.overlay.meeting_intelligence = {'actualSession': {'id': 'historical'}}
        self.assertIsNone(source.linked_transcript(self.overlay))
        self.jobs.assert_not_called()


class QualitySummaryEndpointTests(SimpleTestCase):
    def setUp(self):
        self.enterContext(patch('socket.socket.connect', side_effect=AssertionError('No live services')))
        self.overlay = review()
        lifecycle.submit(self.overlay, self.overlay.answers)
        self.before = deepcopy(self.overlay.answers)
        self.definition = {'migratedForm': True, 'readOnly': True, 'sections': [],
            'instance': {'targetDate': '2026-12-08'}, 'template': {'reviewTypeCode': 'aptem_progress_review'}}
        self.account = SimpleNamespace(role='staff', email=self.overlay.owner_email, display_name='Synthetic Coach')
        for module in (endpoint, upload):
            self.enterContext(patch.object(module, '_coach_review', return_value=(self.overlay.owner_email, self.definition)))
        self.enterContext(patch('coach_api.views._owned_migrated_overlay', return_value=self.overlay))
        self.enterContext(patch.object(endpoint.transaction, 'atomic', side_effect=nullcontext))
        self.release = self.enterContext(patch.object(endpoint, 'release'))
        self.binding = source.meeting_binding(self.overlay, job())
        self.text = self.enterContext(patch.object(endpoint, 'linked_transcript', return_value=(TEXT,
            {'source': 'quality_transcript', 'qualityJobKey': 'evidence:synthetic', 'qualityMeeting': self.binding})))
        self.verify = self.enterContext(patch.object(endpoint, 'verify_suggestion', return_value=True))
        self.enterContext(patch.object(source, 'verify_suggestion', return_value=True))
        self.ai = self.enterContext(patch('coach_api.views.openai_meeting_summary',
            return_value=({'overview': 'Agreed next steps.'}, 'mock-model')))

    def request(self, **extra):
        body = {'generateSummary': True, 'answerVersion': self.overlay.updated_at.isoformat(),
                'reviewRevision': 0, **extra}
        request = RequestFactory().post('/from-teams', json.dumps(body), content_type='application/json')
        request.login_account = self.account
        return unwrap(endpoint.migrated_review_teams_summary)(request, self.overlay.event_key)

    def test_generates_without_picker_and_keeps_signatures_and_completion_pending(self):
        response = self.request()
        self.assertEqual(response.status_code, 200, response.content)
        payload = json.loads(response.content)
        self.assertEqual(payload['summaryBinding']['suggestionSource'], 'quality_transcript')
        self.assertIn('Agreed next steps.', payload['summaryBinding']['suggestionText'])
        self.assertEqual(self.overlay.meeting_intelligence['qualityMeeting'], self.binding)
        self.assertEqual(self.overlay.answers, self.before)
        self.assertEqual(self.overlay.status, 'awaiting-signature')
        self.assertIsNone(summary_addendum(self.overlay))
        self.overlay.migrated_signatures.delete.assert_not_called()
        self.ai.assert_called_once()
        self.release.assert_called_once()

    def test_client_cannot_choose_a_meeting(self):
        response = self.request(jobKey='other')
        self.assertEqual(response.status_code, 409)
        self.text.assert_not_called()
        self.ai.assert_not_called()

    def test_generates_during_preparation_with_current_draft_context(self):
        self.overlay.status = 'in-progress'
        self.definition.update(readOnly=False, sections=[{'fields': [
            {'id': 'action', 'title': 'Agreed action', 'fieldType': 'text', 'answer': 'Saved'}]}])
        response = self.request(reviewAnswers={'action': 'Current draft'})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.ai.call_args.args[0].review_context['questions'][0]['answer'], 'Current draft')
        self.assertEqual(self.overlay.answers['action'], self.before['action'])
        self.assertEqual(self.overlay.status, 'in-progress')

    def test_booked_meeting_without_quality_uses_existing_teams_generation(self):
        self.text.return_value = None
        with patch('coach_api.migrated_intelligence_views.migrated_review_check_session',
                   return_value=JsonResponse({'artifacts': []})) as teams:
            response = self.request()
        self.assertEqual(response.status_code, 200)
        teams.assert_called_once()
        self.ai.assert_not_called()
        self.release.assert_not_called()

    def test_non_coach_and_foreign_accounts_are_forbidden(self):
        for role, email in [('learner', self.overlay.owner_email), ('employer', self.overlay.owner_email),
                            ('super-admin', self.overlay.owner_email), ('staff', 'other@example.invalid')]:
            self.account = SimpleNamespace(role=role, email=email)
            self.assertEqual(self.request().status_code, 403)
        self.text.assert_not_called(); self.ai.assert_not_called()

    def test_old_version_and_reopened_review_cannot_generate(self):
        self.assertEqual(self.request(answerVersion='old').status_code, 409)
        self.assertEqual(self.request(reviewRevision=99).status_code, 409)
        self.ai.assert_not_called()

    def test_readonly_completed_preview_and_template_conflict_reject_generation(self):
        for changes in ({'readOnly': True}, {'readOnly': False, 'previewOnly': True},
                        {'readOnly': False, 'templateSync': {'status': 'conflict'}}):
            self.overlay.status = 'in-progress'
            self.definition.update(changes)
            self.assertEqual(self.request().status_code, 409)
        self.overlay.status = 'completed'
        self.assertEqual(self.request().status_code, 409)
        self.ai.assert_not_called()

    def test_changed_source_during_generation_does_not_save_the_suggestion(self):
        self.verify.side_effect = [True, False]
        response = self.request()
        self.assertEqual(response.status_code, 409)
        self.assertNotIn('latestSummarySuggestion', self.overlay.meeting_intelligence)
        self.assertEqual(self.overlay.answers, self.before)
        self.release.assert_called_once()

    def test_source_error_never_calls_ai_or_changes_answers(self):
        self.text.side_effect = ValueError('No saved transcript')
        self.assertEqual(self.request().status_code, 409)
        self.ai.assert_not_called()
        self.assertEqual(self.overlay.answers, self.before)

    def test_provider_failure_is_visible_and_preserves_the_answer(self):
        self.ai.side_effect = RuntimeError('Provider unavailable')
        with patch.object(upload, 'summary_generation_error', return_value={'message': 'Try again.', 'requestId': 'synthetic'}):
            response = self.request()
        self.assertEqual(response.status_code, 207)
        self.assertEqual(json.loads(response.content)['summaryBinding']['generationStatus'], 'failed')
        self.assertEqual(self.overlay.answers, self.before)

    def test_unverified_saved_suggestion_is_hidden(self):
        self.request()
        with patch.object(source, 'verify_suggestion', return_value=False):
            result = generation.summary_binding_response(self.overlay)
        self.assertNotIn('suggestionText', result)
        self.assertEqual(result['generationStatus'], 'unavailable')
