"""Progress Review signatures and summary additions without external services."""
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
from .review_sources import ReviewIdentityConflict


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

    def legacy_submit(self):
        self.submit()
        state = policy.saved_state(self.overlay)
        state.update(version=1, signedContentHash=policy.signed_content_hash(self.overlay),
                     signatureNotice='The Meeting Summary is saved separately.')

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

    def test_submit_without_summary_waits_for_signatures_only(self):
        self.submit()
        self.assertEqual(self.overlay.status, 'awaiting-signature')
        self.assertEqual(policy.saved_state(self.overlay)['version'], 2)
        self.assertEqual(policy.presentation(self.overlay)['stage'], 'awaiting-signatures')
        self.assertNotIn('summary', self.overlay.answers)

    @patch('coach_api.models.MigratedReviewSignature.objects.filter')
    def test_coach_list_reports_only_outstanding_steps_for_each_visible_owned_form(self, signatures):
        self.submit()
        second = review('PR_SKILLS_RADAR')
        second.pk = 202
        second.event_key = 'imported-review:second'
        second.answers['summary'] = 'Accepted summary'
        lifecycle.submit(second, second.answers)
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
        self.assertEqual(rows[0]['progressReviewSignoff'], {'pendingRoles': []})
        self.assertEqual(rows[1]['progressReviewSignoff'], {'pendingRoles': ['participant', 'employer']})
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

    def test_addition_endpoint_leaves_editable_drafts_intact(self):
        before = deepcopy(self.overlay.answers)
        response, mirror = self.save()
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.overlay.status, 'in-progress')
        self.assertEqual(self.overlay.answers, before)
        self.assertFalse(policy.saved_state(self.overlay))
        self.overlay.migrated_signatures.delete.assert_not_called()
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

    def test_pr_summary_is_only_writable_by_the_coach(self):
        from .migrated_respondents import writable_keys

        roles = ['participant', 'employer']
        for field in self.overlay.template_snapshot['sections'][0]['fields']:
            field['respondentRoles'] = roles
        for role in roles:
            self.assertEqual(writable_keys(self.overlay, role), {'action'})

    def test_historical_submitted_review_retains_original_policy(self):
        self.overlay.status = 'awaiting-signature'
        self.assertIsNone(policy.presentation(self.overlay))
        response, _ = self.save()
        self.assertEqual(response.status_code, 409)

    def test_last_required_signature_completes_without_summary(self):
        self.submit()
        with patch.object(endpoints, 'sign') as sign, patch.object(endpoints, '_mirror_status') as mirror:
            unwrap(endpoints._sign_and_complete)(self.overlay, 'employer', account=self.account, signature='image')
        sign.assert_called_once()
        mirror.assert_called_once_with(self.overlay)
        self.assertEqual(self.overlay.status, 'completed')
        self.assertIsNotNone(self.overlay.completed_at)

    def test_party_sign_reports_the_booking_conflict_after_leaving_the_transaction(self):
        account = SimpleNamespace(pk=4, role='learner')
        request = RequestFactory().post('/party-sign', {'signature': 'synthetic'}, content_type='application/json')
        conflict = ReviewIdentityConflict('More than one booking matches the imported Review.')
        with patch.object(endpoints, 'authenticate_request', return_value=account), \
                patch.object(endpoints.transaction, 'atomic') as atomic, \
                patch.object(endpoints, '_party_overlay', side_effect=conflict), \
                patch.object(endpoints, '_sign_and_complete') as sign, \
                self.assertLogs(endpoints.logger, level='WARNING'):
            response = unwrap(endpoints.migrated_review_party_sign)(request, self.overlay.event_key)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(json.loads(response.content)['code'], 'review_association_conflict')
        self.assertIn(str(conflict), json.loads(response.content)['detail'])
        self.assertIs(atomic.return_value.__exit__.call_args.args[1], conflict)
        sign.assert_not_called()

    def test_party_sign_provides_a_support_reference_without_exposing_error_data(self):
        account = SimpleNamespace(pk=4, role='learner')
        request = RequestFactory().post('/party-sign', {'signature': 'synthetic'}, content_type='application/json')
        request.request_id = 'test-request-id'
        with patch.object(endpoints, 'authenticate_request', return_value=account), \
                patch.object(endpoints.transaction, 'atomic', side_effect=nullcontext), \
                patch.object(endpoints, '_party_overlay', side_effect=RuntimeError('sensitive error data')), \
                self.assertLogs(endpoints.logger, level='ERROR') as logs:
            response = unwrap(endpoints.migrated_review_party_sign)(request, self.overlay.event_key)
        self.assertEqual(response.status_code, 500)
        self.assertIn('test-request-id', json.loads(response.content)['detail'])
        self.assertNotIn('sensitive error data', response.content.decode())
        self.assertNotIn('sensitive error data', '\n'.join(logs.output))

    def test_party_sign_reports_monthly_log_failure_after_the_review_signature(self):
        account = SimpleNamespace(pk=4, role='learner')
        request = RequestFactory().post('/party-sign', {
            'signature': 'synthetic', 'applyMonthlyLogSignature': True,
        }, content_type='application/json')
        with patch.object(endpoints, 'authenticate_request', return_value=account), \
                patch.object(endpoints.transaction, 'atomic', side_effect=nullcontext), \
                patch.object(endpoints, '_party_overlay', return_value=self.overlay), \
                patch.object(endpoints, 'check_revision'), \
                patch.object(endpoints, '_sign_and_complete') as sign, \
                patch('coach_api.views._imported_review_definition', return_value={}), \
                patch.object(endpoints.migrated_monthly_log, 'signing_option', return_value={'month': '2026-12'}), \
                patch.object(endpoints.migrated_monthly_log, 'record_request') as record, \
                patch.object(endpoints.migrated_monthly_log, 'sync_request', side_effect=RuntimeError), \
                self.assertLogs(endpoints.logger, level='ERROR'):
            response = unwrap(endpoints.migrated_review_party_sign)(request, self.overlay.event_key)
        self.assertEqual(response.status_code, 200)
        result = json.loads(response.content)
        self.assertTrue(result['signed'])
        self.assertEqual(result['monthlyLogSync']['status'], 'failed')
        sign.assert_called_once_with(self.overlay, 'participant', account=account, signature='synthetic')
        record.assert_called_once_with(self.overlay, account, '2026-12')
        self.assertNotIn('summary', self.overlay.answers)

    def test_explicit_complete_requires_every_required_signature(self):
        self.overlay.migrated_signatures.values_list.return_value = ['advisor', 'participant']
        self.submit()
        with self.assertRaisesRegex(ValueError, 'All required signatures'):
            lifecycle.complete(self.overlay)

    def test_submit_without_required_signatures_or_summary_completes(self):
        self.overlay.template_snapshot['signatures'] = dict.fromkeys(['advisor', 'participant', 'employer'], False)
        self.overlay.migrated_signatures.values_list.return_value = []
        with patch.object(lifecycle.transaction, 'atomic', side_effect=nullcontext):
            self.submit()
        self.assertEqual(self.overlay.status, 'completed')
        self.assertTrue(policy.can_add_summary(self.overlay))

    def test_completed_review_addition_stamps_author_and_keeps_original_and_signatures(self):
        self.overlay.answers['summary'] = 'Summary that the attendees signed'
        self.submit()
        lifecycle.complete(self.overlay)
        completed_at = self.overlay.completed_at
        previous = deepcopy(self.overlay.answers)
        response, mirror = self.save()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.overlay.status, 'completed')
        self.assertEqual(self.overlay.answers, previous)
        self.assertEqual(self.overlay.completed_at, completed_at)
        addition = policy.presentation(self.overlay)['addendum']
        self.assertEqual(addition['text'], 'Reviewed evidence and agreed the next steps.')
        self.assertEqual(addition['savedBy'], self.account.email)
        self.assertTrue(addition['savedAt'])
        self.assertFalse(policy.can_add_summary(self.overlay))
        self.overlay.migrated_signatures.delete.assert_not_called()
        self.overlay.save.assert_called_with(update_fields=['meeting_intelligence', 'updated_at'])
        mirror.assert_not_called()
        response, retry_mirror = self.save(answerVersion='stale-from-connection-retry')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(policy.presentation(self.overlay)['addendum'], addition)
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
            self.assertIsNone(policy.summary_addendum(self.overlay))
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

    def test_modifying_the_inline_summary_invalidates_the_signed_revision(self):
        self.overlay.answers['summary'] = 'Attendees agreed on the plan.'
        self.submit()
        self.overlay.answers['summary'] = 'Changed after sending.'
        with self.assertRaisesRegex(ValueError, 'signed review answers changed'):
            lifecycle.complete(self.overlay)

    def test_only_assigned_coach_can_save(self):
        self.submit()
        for role, email in [('learner', self.account.email), ('employer', self.account.email),
                            ('staff', 'other-coach@example.invalid')]:
            self.account = SimpleNamespace(pk=4, role=role, email=email)
            response, mirror = self.save()
            self.assertEqual(response.status_code, 403)
            mirror.assert_not_called()

    def test_completed_review_cannot_replace_an_approved_addition(self):
        self.submit()
        lifecycle.complete(self.overlay)
        self.save()
        response, _ = self.save(summary='Different summary')
        self.assertEqual(response.status_code, 409)

    def test_pending_and_completed_pr_allow_generation_until_an_addition_is_approved(self):
        self.submit()
        definition = {'migratedForm': True, 'readOnly': True, 'instance': {'status': 'awaiting-signature'}}
        booking = SimpleNamespace(status='awaiting-signature')
        self.assertTrue(_can_generate(self.overlay))
        self.assertIsNone(_check_writable(self.overlay, booking, definition))
        lifecycle.complete(self.overlay)
        self.assertTrue(_can_generate(self.overlay))
        self.save()
        self.assertFalse(_can_generate(self.overlay))
        for status, family, metadata in [('completed', 'MCM', {}), ('awaiting-signature', 'PR', {})]:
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
        self.assertIsNone(policy.summary_addendum(self.overlay))
        self.assertTrue(binding['replacementAvailable'])

    def test_pdf_preserves_legacy_summary_scope_and_coach_timestamp(self):
        from .migrated_review_pdf import review_pdf_data
        self.legacy_submit()
        self.overlay.answers['summary'] = 'Legacy official summary'
        policy.saved_state(self.overlay).update(
            summaryHash=policy._hash(self.overlay.answers['summary']),
            summarySavedAt='2026-12-16T12:00:00Z', summarySavedBy=self.account.email,
        )
        definition, _ = review_pdf_data(self.overlay, {}, learner_name='Synthetic Learner', learner_email='',
                                        programme='', scheduled_date='', coach_name='Synthetic Coach')
        field = definition['sections'][0]['fields'][1]
        self.assertIn(policy.saved_state(self.overlay)['signatureNotice'], field['configuration']['description'])
        self.assertIn(policy.saved_state(self.overlay)['summarySavedAt'], field['configuration']['description'])

    def test_late_addition_does_not_enter_the_signed_pdf(self):
        from .migrated_review_pdf import review_pdf_data

        def pdf_data():
            return review_pdf_data(self.overlay, {}, learner_name='Synthetic Learner', learner_email='',
                                   programme='', scheduled_date='', coach_name='Synthetic Coach')

        self.submit()
        lifecycle.complete(self.overlay)
        original = pdf_data()
        response, _ = self.save()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(pdf_data(), original)
        self.assertNotIn('summary', self.overlay.answers)

    def test_preview_and_complete_legacy_review_with_all_signatures(self):
        from .management.commands import complete_signed_progress_reviews as reconciliation

        self.legacy_submit()
        command = reconciliation.Command()
        with (
            patch.object(reconciliation, '_imported_review_definition', return_value={'migratedForm': True}),
            patch.object(reconciliation, '_owned_migrated_overlay', return_value=self.overlay) as owned,
            patch.object(reconciliation, '_mirror_status') as mirror,
            patch.object(reconciliation.transaction, 'atomic', side_effect=nullcontext),
        ):
            self.overlay.save.reset_mock()
            self.assertTrue(command.process(self.overlay, apply=False))
            self.overlay.save.assert_not_called()
            owned.assert_not_called()
            mirror.assert_not_called()

            self.overlay.migrated_signatures.values_list.return_value = ['advisor', 'participant']
            with self.assertRaisesRegex(ValueError, 'All required signatures'):
                command.process(self.overlay, apply=True)
            self.overlay.save.assert_not_called()

            self.overlay.migrated_signatures.values_list.return_value = ['advisor', 'participant', 'employer']
            self.assertTrue(command.process(self.overlay, apply=True))
            self.assertEqual(self.overlay.status, 'completed')
            self.assertNotIn('summary', self.overlay.answers)
            mirror.assert_called_once_with(self.overlay)
            self.assertFalse(command.process(self.overlay, apply=True))
            self.overlay.migrated_signatures.delete.assert_not_called()

    def test_transcript_upload_after_signing_rechecks_status_and_ownership_after_generation(self):
        from . import migrated_summary_upload as upload
        from . import views
        for changed in ('none', 'owner', 'completed', 'approved'):
            with self.subTest(changed=changed):
                self.overlay = review()
                self.submit()
                before = deepcopy(self.overlay.answers)
                definition = {'migratedForm': True, 'readOnly': True, 'sections': [],
                              'template': {'reviewTypeCode': 'aptem_progress_review'}}
                def generate(*args):
                    if changed == 'completed':
                        self.overlay.status = 'completed'
                    elif changed == 'approved':
                        policy.add_summary(self.overlay, 'Approved in another tab.', self.account.email)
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
                self.assertEqual(response.status_code, 200 if changed in {'none', 'completed'} else 409)
                self.assertEqual(self.overlay.answers, before)
                self.assertFalse(policy.summary_saved(self.overlay))
