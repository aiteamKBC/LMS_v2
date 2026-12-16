"""Deferred PR summary lifecycle; no real users, database or external services."""
from contextlib import nullcontext
from copy import deepcopy
from inspect import unwrap
import json
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.http import JsonResponse
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import RequestFactory, SimpleTestCase
from django.utils import timezone

from . import migrated_completion as lifecycle
from . import migrated_completion_views as endpoints
from . import progress_review_completion as policy
from .migrated_intelligence_views import _check_writable
from .migrated_summary_generation import apply_suggestion, summary_binding_response
from .migrated_summary_upload import _can_generate


def review(family='PR'):
    return SimpleNamespace(
        pk=101, learner_id=102, source_review_id=103, owner_email='coach@example.invalid', event_key='imported-review:synthetic',
        template_snapshot={'templateSource': {'family': family}, 'sections': [{
            'key': 'review', 'title': 'Review', 'fields': [
                {'key': 'action', 'title': 'Agreed action', 'aptemType': 13, 'mandatory': True},
                {'key': 'summary', 'title': 'Meeting Summary', 'aptemType': 13, 'mandatory': True,
                 'semanticKey': 'meeting_summary'},
            ],
        }]}, answers={'action': 'Upload evidence'}, signature_requirements={
            'advisor': True, 'participant': True, 'employer': True},
        progress_snapshot=None, meeting_intelligence={}, status='in-progress', completed_at=None,
        updated_at=timezone.now(), save=Mock(), migrated_signatures=Mock(),
    )


class ProgressReviewCompletionTests(SimpleTestCase):
    def setUp(self):
        self.overlay = review()
        self.overlay.migrated_signatures.values_list.return_value = ['advisor', 'participant', 'employer']
        self.account = SimpleNamespace(pk=4, role='staff', email='coach@example.invalid', display_name='Synthetic Coach')

    def submit(self):
        lifecycle.submit(self.overlay, self.overlay.answers)

    def save(self, **payload):
        data = {'summary': 'Reviewed evidence and agreed the next steps.',
                'answerVersion': self.overlay.updated_at.isoformat(), 'reviewRevision': 0, **payload}
        request = RequestFactory().post('/summary/finalise', json.dumps(data), content_type='application/json')
        request.login_account = self.account
        with patch.object(endpoints, '_coach_review', return_value=('coach@example.invalid', {'migratedForm': True})), \
                patch.object(endpoints, '_locked_overlay', return_value=self.overlay), \
                patch.object(endpoints.transaction, 'atomic', side_effect=nullcontext), \
                patch.object(endpoints, '_response', return_value=JsonResponse({'ok': True})), \
                patch.object(endpoints, '_mirror_status') as mirror:
            response = unwrap(endpoints.progress_review_summary_save)(request, self.overlay.event_key)
        return response, mirror

    def test_submit_without_summary_freezes_other_answers_and_waits(self):
        self.submit()
        self.assertEqual(self.overlay.status, 'awaiting-signature')
        self.assertFalse(policy.completion_ready(self.overlay))
        self.assertEqual(policy.presentation(self.overlay)['stage'], 'awaiting-summary')
        self.assertNotIn('summary', self.overlay.answers)

    @patch('coach_api.models.MigratedReviewSignature.objects.filter')
    def test_coach_list_reports_only_outstanding_steps_for_each_visible_owned_form(self, signatures):
        self.submit()
        second = review('PR_SKILLS_RADAR')
        second.pk = 202
        second.event_key = 'imported-review:second'
        lifecycle.submit(second, second.answers)
        second.answers['summary'] = 'Accepted summary'
        policy.accept_summary(second, 'coach@example.invalid')
        rows = [
            {'eventKey': key, 'formEventKey': form.event_key, 'migratedForm': True, 'status': 'awaiting-signature'}
            for key, form in [('calendar-a', self.overlay), ('calendar-b', second)]
        ]
        rows.append({**rows[0], 'eventKey': 'unlinked'})
        rows.append({**rows[1], 'formEventKey': self.overlay.event_key})
        signatures.return_value.values_list.return_value = [
            (101, 'advisor'), (101, 'participant'), (101, 'employer'), (202, 'advisor'),
        ]
        overlays = {'calendar-a': self.overlay, 'calendar-b': second}
        policy.annotate_signoff(rows, overlays, self.account.email)
        self.assertEqual(rows[0]['progressReviewSignoff'], {'pendingRoles': [], 'summaryPending': True})
        self.assertEqual(rows[1]['progressReviewSignoff'], {'pendingRoles': ['participant', 'employer'], 'summaryPending': False})
        self.assertNotIn('progressReviewSignoff', rows[2])
        self.assertNotIn('progressReviewSignoff', rows[3])
        signatures.assert_called_once_with(overlay_id__in={101, 202})
        signatures.return_value.values_list.assert_called_once_with('overlay_id', 'role')

    @patch('coach_api.models.MigratedReviewSignature.objects.filter')
    def test_coach_list_skips_history_unsubmitted_and_other_owners(self, signatures):
        row = {'eventKey': 'shown', 'formEventKey': self.overlay.event_key, 'status': 'awaiting-signature', 'migratedForm': True}
        overlays = {'shown': self.overlay}
        policy.annotate_signoff([row], overlays, self.account.email)
        self.submit()
        for changes, owner in [({'migratedForm': False}, self.account.email), ({'status': 'completed'}, self.account.email),
                               ({}, 'other@example.invalid')]:
            invisible = {**row, **changes}
            policy.annotate_signoff([invisible], overlays, owner)
            self.assertNotIn('progressReviewSignoff', invisible)
        signatures.assert_not_called()

    def test_save_summary_draft_preserves_other_answers_without_completion(self):
        before = deepcopy(self.overlay.answers)
        response, mirror = self.save()
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.overlay.status, 'in-progress')
        self.assertEqual(self.overlay.answers['action'], before['action'])
        self.assertEqual(self.overlay.answers['summary'], 'Reviewed evidence and agreed the next steps.')
        self.assertFalse(policy.saved_state(self.overlay))
        self.overlay.migrated_signatures.delete.assert_not_called()
        mirror.assert_not_called()

    def test_summary_draft_does_not_require_other_mandatory_answers(self):
        self.overlay.answers = {}
        response, mirror = self.save()
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(set(self.overlay.answers), {'summary'})
        self.assertEqual(self.overlay.status, 'in-progress')
        mirror.assert_not_called()

    def test_other_required_answers_still_block_submit(self):
        with self.assertRaises(ValueError):
            lifecycle.submit(self.overlay, {})
        self.assertEqual(self.overlay.status, 'in-progress')
        self.assertFalse(policy.saved_state(self.overlay))

    def test_both_pr_families_opt_in_but_mcm_and_psp_do_not(self):
        for family in ('PR', 'PR_SKILLS_RADAR'):
            self.assertTrue(policy.begin_signing(review(family)))
        for family in ('MCM', 'PSP'):
            other = review(family)
            self.assertFalse(policy.begin_signing(other))
            with self.assertRaises(ValueError):
                lifecycle.submit(other, other.answers)

    def test_historical_submitted_review_retains_original_policy(self):
        self.overlay.status = 'awaiting-signature'
        self.assertIsNone(policy.presentation(self.overlay))
        self.assertTrue(policy.completion_ready(self.overlay))
        response, _ = self.save()
        self.assertEqual(response.status_code, 409)

    def test_last_signature_does_not_complete_until_coach_saves(self):
        self.submit()
        with patch.object(endpoints, 'sign') as sign, patch.object(endpoints, 'complete') as complete:
            unwrap(endpoints._sign_and_complete)(self.overlay, 'employer', account=self.account, signature='image')
        sign.assert_called_once()
        complete.assert_not_called()

    def test_explicit_complete_cannot_bypass_summary_save(self):
        self.submit()
        self.overlay.answers['summary'] = 'Generated draft only'
        with self.assertRaisesRegex(ValueError, 'coach must save'):
            lifecycle.complete(self.overlay)

    def test_save_with_all_signatures_completes_and_mirrors_once(self):
        self.submit()
        previous = deepcopy(self.overlay.answers)
        response, mirror = self.save()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.overlay.status, 'completed')
        self.assertIsNotNone(self.overlay.completed_at)
        self.assertEqual(self.overlay.answers['action'], previous['action'])
        self.assertTrue(policy.summary_saved(self.overlay))
        self.overlay.migrated_signatures.delete.assert_not_called()
        mirror.assert_called_once_with(self.overlay)
        completed_at = self.overlay.completed_at
        response, retry_mirror = self.save()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.overlay.completed_at, completed_at)
        retry_mirror.assert_not_called()

    def test_save_before_last_signature_then_sign_completes(self):
        self.submit()
        self.overlay.migrated_signatures.values_list.return_value = ['advisor']
        response, mirror = self.save()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.overlay.status, 'awaiting-signature')
        self.assertEqual(policy.presentation(self.overlay)['stage'], 'awaiting-signatures')
        mirror.assert_not_called()
        self.overlay.migrated_signatures.values_list.return_value = ['advisor', 'participant', 'employer']
        with patch.object(endpoints, 'sign'), patch.object(endpoints, '_mirror_status') as mirror:
            unwrap(endpoints._sign_and_complete)(self.overlay, 'employer', account=self.account, signature='image')
        self.assertEqual(self.overlay.status, 'completed')
        mirror.assert_called_once()

    def test_save_rejects_old_version_and_reopen_revision(self):
        self.submit()
        for payload in ({'answerVersion': 'stale'}, {'reviewRevision': 1}):
            response, mirror = self.save(**payload)
            self.assertEqual(response.status_code, 409)
            self.assertNotIn('summary', self.overlay.answers)
            mirror.assert_not_called()

    def test_save_cannot_mutate_other_fields_or_clear_summary(self):
        self.submit()
        for payload in ({'answers': {'action': 'replaced'}}, {'summary': ''}, {'summary': 42}):
            response, _ = self.save(**payload)
            self.assertEqual(response.status_code, 400)
        self.assertEqual(self.overlay.answers, {'action': 'Upload evidence'})

    def test_save_and_sign_reject_changed_signed_answers(self):
        self.submit()
        self.overlay.answers['action'] = 'Changed after submission'
        with self.assertRaisesRegex(ValueError, 'signed review answers changed'):
            lifecycle.sign(self.overlay, 'advisor', account=self.account, signature='image')
        response, _ = self.save()
        self.assertEqual(response.status_code, 409)

    def test_only_assigned_coach_can_save(self):
        self.submit()
        for role, email in [('learner', self.account.email), ('employer', self.account.email),
                            ('staff', 'other-coach@example.invalid')]:
            self.account = SimpleNamespace(pk=4, role=role, email=email)
            response, mirror = self.save()
            self.assertEqual(response.status_code, 403)
            mirror.assert_not_called()

    def test_completed_review_cannot_change_summary(self):
        self.submit()
        self.save()
        response, _ = self.save(summary='Different summary')
        self.assertEqual(response.status_code, 409)

    def test_pending_pr_allows_generation_but_completed_mcm_and_legacy_do_not(self):
        self.submit()
        definition = {'migratedForm': True, 'readOnly': True, 'instance': {'status': 'awaiting-signature'}}
        booking = SimpleNamespace(status='awaiting-signature')
        self.assertTrue(_can_generate(self.overlay))
        self.assertIsNone(_check_writable(self.overlay, booking, definition))
        for status, family, metadata in [('completed', 'PR', self.overlay.meeting_intelligence),
                                          ('awaiting-signature', 'MCM', {}), ('awaiting-signature', 'PR', {})]:
            other = review(family)
            other.status, other.meeting_intelligence = status, metadata
            self.assertFalse(_can_generate(other))
            self.assertEqual(_check_writable(other, booking, definition).status_code, 409)

    def test_generation_preserves_signed_answers_and_does_not_accept_summary(self):
        self.submit()
        before = deepcopy(self.overlay.answers)
        state = deepcopy(self.overlay.meeting_intelligence)
        with patch('coach_api.views.meeting_summary_plain_text', return_value='Generated summary'):
            result = apply_suggestion(self.overlay, state, {'overview': 'Generated summary'}, {'source': 'uploaded_transcript'})
            self.overlay.meeting_intelligence = state
            binding = summary_binding_response(self.overlay)
        self.assertEqual(result['status'], 'read-only')
        self.assertEqual(self.overlay.answers, before)
        self.assertFalse(policy.completion_ready(self.overlay))
        self.assertTrue(binding['replacementAvailable'])

    def test_pdf_records_separate_summary_scope_and_coach_timestamp(self):
        from .migrated_review_pdf import review_pdf_data
        self.submit()
        self.save()
        definition, _ = review_pdf_data(self.overlay, {}, learner_name='Synthetic Learner', learner_email='',
                                        programme='', scheduled_date='', coach_name='Synthetic Coach')
        field = definition['sections'][0]['fields'][1]
        self.assertIn(policy.SIGNATURE_NOTICE, field['configuration']['description'])
        self.assertIn(policy.saved_state(self.overlay)['summarySavedAt'], field['configuration']['description'])

    def test_transcript_upload_after_signing_rechecks_status_and_ownership_after_generation(self):
        from . import migrated_summary_upload as upload
        from . import views
        for changed in ('none', 'owner', 'completed'):
            with self.subTest(changed=changed):
                self.overlay = review()
                self.submit()
                before = deepcopy(self.overlay.answers)
                definition = {'migratedForm': True, 'readOnly': True, 'sections': [],
                              'template': {'reviewTypeCode': 'aptem_progress_review'}}
                def generate(*args):
                    if changed == 'completed':
                        self.overlay.status = 'completed'
                    return {'overview': 'Generated upload summary'}, 'test-model'
                with patch.object(upload, '_coach_review', side_effect=[
                    (self.overlay.owner_email, definition),
                    (None, None) if changed == 'owner' else (self.overlay.owner_email, definition),
                ]), patch.object(views, '_owned_migrated_overlay', return_value=self.overlay), \
                        patch.object(upload.transaction, 'atomic', side_effect=nullcontext), \
                        patch.object(upload, 'claim', return_value='test-claim'), \
                        patch.object(upload, 'owns', return_value=True), patch.object(upload, 'release'), \
                        patch.object(views, 'openai_meeting_summary', side_effect=generate):
                    request = RequestFactory().post('/summary/from-upload', {
                        'transcript': SimpleUploadedFile('manual-transcript.txt', b'Learner: I will upload evidence.')})
                    response = unwrap(upload.migrated_review_summary_upload)(request, self.overlay.event_key)
                self.assertEqual(response.status_code, 200 if changed == 'none' else 409)
                self.assertEqual(self.overlay.answers, before)
                self.assertFalse(policy.summary_saved(self.overlay))
