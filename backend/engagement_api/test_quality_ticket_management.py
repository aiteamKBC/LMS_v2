"""Synthetic tickets; SQL, accounts and external ticket operations are mocked."""
from contextlib import nullcontext
from copy import deepcopy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch
from uuid import uuid4

from django.db import DatabaseError
from django.test import RequestFactory
from django.utils import timezone

from . import quality_ticket_management as api
from .quality_tickets import quality_ticket_id
from .models import FeedbackQualityTicket, FeedbackResponse


class QualityManagementTests(unittest.TestCase):
    def setUp(self):
        self.actor = SimpleNamespace(pk=7, display_name='Synthetic Reviewer', email='reviewer@example.test')
        self.response = SimpleNamespace(pk=12, enrolment_id='34')
        self.ticket = dict(id=str(quality_ticket_id(12)), assignedTeam='Quality Team', assignedTo='',
                           status='open', lastUpdate='2026-11-29T09:00:00Z', description='Preserve description',
                           replies=[{'id': 'reply-1', 'body': 'Original learner reply'}], timeline=[])
        self.portal = dict(pk=50, publicId='KBC-000050', status='Open', updatedAt='2026-11-29T09:00:00Z', pending=None)
        self.saved = []
        self.cursor = MagicMock()
        self.cursor.__enter__.return_value = self.cursor

        def sql(query, params):
            if query.startswith('UPDATE public.tickets'):
                self.portal.update(status=params[0], pending=json.loads(params[2]), updatedAt='2026-11-29T10:00:00Z')
        self.cursor.execute.side_effect = sql
        connection = MagicMock()
        connection.cursor.return_value = self.cursor
        self.connections = {'enrolment': connection, 'assistant_conversations': connection}
        self.start_patch('transaction.atomic', side_effect=lambda **_: nullcontext())
        self.start_patch('connections', self.connections)
        self.start_patch('_read_local', side_effect=lambda *_, **__: deepcopy(self.ticket))
        self.start_patch('_portal_rows', side_effect=lambda *_, **__: {self.ticket['id']: deepcopy(self.portal)})

        def save(ticket):
            self.ticket = deepcopy(ticket)
            self.saved.append(deepcopy(ticket))
        self.start_patch('_save_local', side_effect=save)

    def start_patch(self, target, *args, **kwargs):
        patched = patch('engagement_api.quality_ticket_management.' + target, *args, **kwargs)
        value = patched.start()
        self.addCleanup(patched.stop)
        return value

    def body(self, **action):
        return dict(requestId=str(uuid4()), expectedVersion=api._summary(self.ticket, self.portal)['version'], **action)

    def test_note_is_internal_and_does_not_change_learner_replies(self):
        result = api.update(self.response, self.body(action='note', body='Private follow-up'), self.actor)
        self.assertEqual(result['notes'][0]['body'], 'Private follow-up')
        self.assertEqual(self.ticket['replies'], [{'id': 'reply-1', 'body': 'Original learner reply'}])
        self.assertEqual(self.ticket['description'], 'Preserve description')
        public = api.support.public_ticket(self.ticket)
        self.assertNotIn(api.PRIVATE_KEY, public)
        self.assertNotIn('Private follow-up', json.dumps(public))

    def test_note_retries_are_idempotent(self):
        body = self.body(action='note', body='One note')
        api.update(self.response, body, self.actor)
        api.update(self.response, body, self.actor)
        self.assertEqual(len(self.ticket[api.PRIVATE_KEY]['notes']), 1)
        self.assertEqual(len(self.saved), 1)

    def test_reused_request_id_cannot_change_note(self):
        body = self.body(action='note', body='One note')
        api.update(self.response, body, self.actor)
        with self.assertRaises(api.support.TicketError) as error:
            api.update(self.response, {**body, 'body': 'Different note'}, self.actor)
        self.assertEqual(error.exception.status, 409)

    def test_reused_request_id_cannot_change_actor(self):
        body = self.body(action='note', body='One note')
        api.update(self.response, body, self.actor)
        other = SimpleNamespace(pk=8, display_name='Other Reviewer', email='other@example.test')
        with self.assertRaises(api.support.TicketError):
            api.update(self.response, body, other)

    def test_stale_version_does_not_save(self):
        with self.assertRaises(api.support.TicketError) as error:
            api.update(self.response, {**self.body(action='note', body='Keep draft'), 'expectedVersion': '0' * 64}, self.actor)
        self.assertEqual(error.exception.status, 409)
        self.assertEqual(self.saved, [])

    def test_assignment_resolves_active_staff_on_server(self):
        assignee = SimpleNamespace(pk=9, display_name='Assigned Reviewer', email='staff@example.test')
        with patch.object(api, '_eligible_assignees', return_value=[assignee]) as accounts:
            result = api.update(self.response, self.body(action='assign', accountId=9), self.actor)
        accounts.assert_called_once_with([9])
        self.assertEqual(result['assignedAccountId'], 9)
        self.assertEqual(self.ticket['assignedTo'], 'Assigned Reviewer')

    def test_assignment_refuses_non_staff_or_inactive_accounts(self):
        with patch.object(api, '_eligible_assignees', return_value=[]):
            with self.assertRaises(api.support.TicketError):
                api.update(self.response, self.body(action='assign', accountId=9), self.actor)
        self.assertEqual(self.saved, [])

    def test_assignment_can_be_cleared(self):
        self.ticket['assignedTo'] = 'Old Reviewer'
        result = api.update(self.response, self.body(action='assign', accountId=None), self.actor)
        self.assertEqual(result['assignedTo'], '')
        self.assertIsNone(result['assignedAccountId'])

    def test_status_updates_remote_and_local_and_keeps_history(self):
        result = api.update(self.response, self.body(action='status', status='Closed'), self.actor)
        self.assertEqual(self.portal['status'], 'Closed')
        self.assertEqual(self.ticket['status'], 'closed')
        self.assertFalse(result['syncPending'])
        self.assertEqual(self.ticket['timeline'][0]['event'], 'Closed')

    def test_pending_status_updates_both_copies_without_changing_notes_or_assignment(self):
        self.portal['status'] = 'Closed'
        self.ticket.update(status='closed', assignedTo='Synthetic reviewer', _qualityManagement={'notes': [{'body': 'Keep'}]})
        previous = deepcopy(self.ticket)
        result = api.update(self.response, self.body(action='status', status='Pending'), self.actor)
        self.assertEqual(self.portal['status'], 'Pending')
        self.assertEqual(self.ticket['status'], 'pending')
        self.assertFalse(result['syncPending'])
        self.assertEqual(self.ticket['assignedTo'], previous['assignedTo'])
        self.assertEqual(self.ticket[api.PRIVATE_KEY]['notes'], previous[api.PRIVATE_KEY]['notes'])

    def test_status_rejects_values_outside_the_three_supported_portal_states(self):
        with self.assertRaises(api.support.TicketError):
            api.update(self.response, self.body(action='status', status='Resolved'), self.actor)
        self.assertEqual(self.saved, [])

    def test_remote_failure_never_reports_success_or_changes_local(self):
        self.cursor.execute.side_effect = DatabaseError('Synthetic remote failure')
        with self.assertRaises(DatabaseError):
            api.update(self.response, self.body(action='status', status='Closed'), self.actor)
        self.assertEqual(self.saved, [])

    def test_remote_commit_local_failure_is_recoverable_without_duplicate_update(self):
        body = self.body(action='status', status='Closed')
        original_save = api._save_local.side_effect
        api._save_local.side_effect = DatabaseError('Synthetic local failure')
        with self.assertRaises(DatabaseError):
            api.update(self.response, body, self.actor)
        self.assertEqual(self.portal['status'], 'Closed')
        self.assertTrue(api._summary(self.ticket, self.portal)['syncPending'])
        api._save_local.side_effect = original_save
        result = api.update(self.response, self.body(action='sync'), self.actor)
        self.assertFalse(result['syncPending'])
        self.assertEqual(self.ticket['status'], 'closed')
        self.assertEqual(len(self.ticket['timeline']), 1)
        self.assertEqual(self.cursor.execute.call_count, 1)

    def test_remote_partial_failure_can_retry_original_action(self):
        body = self.body(action='status', status='Closed')
        original_save = api._save_local.side_effect
        api._save_local.side_effect = DatabaseError('Synthetic local failure')
        with self.assertRaises(DatabaseError):
            api.update(self.response, body, self.actor)
        api._save_local.side_effect = original_save
        api.update(self.response, body, self.actor)
        self.assertEqual(self.ticket['status'], 'closed')
        self.assertEqual(self.cursor.execute.call_count, 1)

    def test_pending_remote_update_does_not_overwrite_intervening_local_edit(self):
        self.portal['pending'] = dict(requestId=str(uuid4()), hash='a', status='Closed', actor='Reviewer', baseLocalVersion='older')
        self.portal['status'] = 'Closed'
        self.ticket.update(assignedTo='Newer assignee', _qualityManagement={'notes': [{'body': 'Newer note'}]})
        api.update(self.response, self.body(action='sync'), self.actor)
        # Only the status is adopted and the marker acknowledged; other edits stay.
        self.assertEqual(self.ticket['status'], 'closed')
        self.assertEqual(self.ticket['assignedTo'], 'Newer assignee')
        self.assertEqual(self.ticket[api.PRIVATE_KEY]['notes'], [{'body': 'Newer note'}])
        self.assertFalse(api._summary(self.ticket, self.portal)['syncPending'])

    def test_other_ticket_and_learner_identities_are_refused(self):
        for learner, ticket in [('99', self.ticket), ('34', {**self.ticket, 'assignedTeam': 'Other Team'}), ('34', {**self.ticket, 'id': str(uuid4())})]:
            with self.subTest(learner=learner), self.assertRaises(api.support.TicketError):
                api._validate_owner(ticket, learner, self.response)

    def test_missing_remote_copy_is_reported_as_unavailable_not_no_ticket(self):
        summary = api._summary(self.ticket, None)
        self.assertEqual(summary['status'], 'unavailable')
        self.assertTrue(summary['error'])
        self.assertEqual(summary['id'], self.ticket['id'])
        self.assertEqual(len(summary['version']), 64)

    def test_changes_are_refused_while_remote_copy_is_unavailable(self):
        api._portal_rows.side_effect = lambda *_, **__: {}
        with self.assertRaises(api.support.TicketError) as error:
            api.update(self.response, dict(requestId=str(uuid4()), expectedVersion=api._summary(self.ticket, None)['version'],
                                           action='note', body='Note'), self.actor)
        self.assertEqual(error.exception.status, 503)
        self.assertEqual(self.saved, [])

    def test_detail_result_exposes_learner_replies_and_local_status_mismatch(self):
        self.ticket['status'] = 'in-progress'
        result = api._result(self.ticket, self.portal)
        self.assertEqual(result['replies'][0]['body'], 'Original learner reply')
        self.assertEqual(result['localStatus'], 'in-progress')
        self.assertTrue(result['statusMismatch'])
        self.ticket['status'] = 'open'
        self.assertFalse(api._result(self.ticket, self.portal)['statusMismatch'])

    def test_noop_assignment_and_status_are_refused(self):
        self.ticket[api.PRIVATE_KEY] = {'assignedAccountId': 9}
        self.ticket['assignedTo'] = 'Assigned Reviewer'
        assignee = SimpleNamespace(pk=9, display_name='Assigned Reviewer', email='staff@example.test')
        with patch.object(api, '_eligible_assignees', return_value=[assignee]), self.assertRaises(api.support.TicketError):
            api.update(self.response, self.body(action='assign', accountId=9), self.actor)
        with self.assertRaises(api.support.TicketError):
            api.update(self.response, self.body(action='status', status='Open'), self.actor)
        self.assertEqual(self.saved, [])

    def test_stuck_pending_change_adopts_portal_status_when_portal_changed(self):
        pending = dict(requestId=str(uuid4()), hash='a', status='Closed', actor='Reviewer', baseLocalVersion=self.ticket['lastUpdate'])
        self.portal.update(pending=pending, status='Open')
        self.ticket[api.PRIVATE_KEY] = {'notes': [{'body': 'Keep me'}]}
        result = api.update(self.response, self.body(action='sync'), self.actor)
        self.assertFalse(result['syncPending'])
        self.assertEqual(self.ticket['status'], 'open')
        self.assertIn('not confirmed', self.ticket['timeline'][-1]['detail'])
        self.assertEqual(self.ticket[api.PRIVATE_KEY]['notes'], [{'body': 'Keep me'}])
        # Unlocked: an ordinary note now saves.
        api.update(self.response, self.body(action='note', body='After'), self.actor)
        self.assertEqual(len(self.ticket[api.PRIVATE_KEY]['notes']), 2)

    def test_only_explicit_action_fields_are_accepted(self):
        with self.assertRaises(api.support.TicketError):
            api.update(self.response, self.body(action='note', body='Note', learnerId=999), self.actor)
        self.assertEqual(self.saved, [])

    def test_real_portal_status_is_preserved_in_read(self):
        self.portal['status'] = 'Pending'
        self.assertEqual(api._summary(self.ticket, self.portal)['status'], 'Pending')

    def test_explicit_reconcile_persists_a_portal_closure_without_a_retry_marker(self):
        self.portal['status'] = 'Closed'
        self.ticket['assignedTo'] = 'Synthetic reviewer'
        self.ticket[api.PRIVATE_KEY] = {'notes': [{'body': 'Keep private note'}]}
        before = deepcopy(self.ticket)
        result = api.update(self.response, self.body(action='sync'), self.actor)
        self.assertEqual(result['status'], 'Closed')
        self.assertEqual(result['localStatus'], 'closed')
        self.assertFalse(result['statusMismatch'])
        for key in ('assignedTo', 'replies'):
            self.assertEqual(self.ticket[key], before[key])
        self.assertEqual(self.ticket[api.PRIVATE_KEY]['notes'], before[api.PRIVATE_KEY]['notes'])
        self.assertEqual(len(self.saved), 1)
        api.update(self.response, self.body(action='sync'), self.actor)
        self.assertEqual(len(self.saved), 1)
        self.assertEqual(len(self.ticket['timeline']), 1)


class QualityEndpointSecurityTests(unittest.TestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_only_curriculum_and_super_admin_can_read_and_manage(self):
        for role, grants, expected in [('staff', {'curriculum'}, 200), ('admin', {'super-admin'}, 200),
                                       ('staff', {'support'}, 403), ('learner', {'curriculum'}, 403),
                                       ('employer', {'curriculum'}, 403)]:
            actor = SimpleNamespace(role=role, is_active=True)
            for method in ('GET', 'POST'):
                with self.subTest(role=role, grants=grants, method=method), \
                        patch('login.permissions.authenticate_request', return_value=actor), \
                        patch('login.permissions._accesses_of', return_value=frozenset(grants)), \
                        patch.object(api.FeedbackResponse.objects, 'filter') as responses, \
                        patch.object(api, '_read_local', return_value=None), \
                        patch.object(api, 'update', return_value={'id': 'synthetic'}), \
                        patch.object(api, '_eligible_assignees', return_value=[]):
                    responses.return_value.exclude.return_value.first.return_value = SimpleNamespace(pk=1)
                    request = getattr(self.factory, method.lower())('/quality-tickets/1/', data='{}' if method == 'POST' else None, content_type='application/json')
                    request._dont_enforce_csrf_checks = True
                    result = api.detail(request, 1)
                    self.assertEqual(result.status_code, expected)
                    if expected == 403:
                        responses.assert_not_called()

    def test_missing_csrf_is_refused_before_mutation(self):
        with patch.object(api, 'update') as update:
            result = api.detail(self.factory.post('/quality-tickets/1/', data='{}', content_type='application/json'), 1)
        self.assertEqual(result.status_code, 403)
        update.assert_not_called()

    def test_unauthenticated_read_is_refused(self):
        with patch('login.permissions.authenticate_request', return_value=None):
            self.assertEqual(api.detail(self.factory.get('/quality-tickets/1/'), 1).status_code, 401)

    def test_batch_is_curriculum_scoped_and_rejects_unbounded_or_invalid_ids(self):
        actor = SimpleNamespace(role='staff', is_active=True)
        with patch('login.permissions.authenticate_request', return_value=actor), \
                patch('login.permissions._accesses_of', return_value=frozenset({'curriculum'})), \
                patch.object(api.FeedbackResponse.objects, 'filter') as responses, \
                patch.object(api, 'summaries', return_value={}) as summaries:
            for value in ['', '1,abc', ',1', ','.join(str(i + 1) for i in range(201))]:
                with self.subTest(value=value[:20]):
                    result = api.collection(self.factory.get('/quality-tickets/', {'responses': value}))
                    self.assertEqual(result.status_code, 400)
            responses.assert_not_called()
            responses.return_value.exclude.return_value.values.return_value = [{'pk': 12}]
            result = api.collection(self.factory.get('/quality-tickets/', {'responses': '12,13'}))
            self.assertEqual(result.status_code, 200)
            responses.assert_called_once_with(pk__in=[12, 13], status='completed')
            responses.return_value.exclude.assert_called_once_with(form__title__iregex=r'\(\s*t\s*\)')
            summaries.assert_called_once_with([{'responseId': 12}], automation_ready=True)

    def test_schema_connection_errors_are_not_hidden_as_successful_empty_tickets(self):
        actor = SimpleNamespace(role='staff', is_active=True)
        with patch('login.permissions.authenticate_request', return_value=actor), \
                patch('login.permissions._accesses_of', return_value=frozenset({'curriculum'})), \
                patch.object(api.FeedbackResponse.objects, 'filter') as responses, \
                patch.object(api, 'automation_schema_ready', side_effect=DatabaseError('Synthetic database offline')), \
                patch.object(api, 'summaries') as summaries:
            responses.return_value.exclude.return_value.values.return_value = [{'pk': 12}]
            result = api.collection(self.factory.get('/quality-tickets/', {'responses': '12'}))
        self.assertEqual(result.status_code, 503)
        summaries.assert_not_called()


class GeneralManagementTests(unittest.TestCase):
    def setUp(self):
        FeedbackQualityTicket.objects.all().delete()
        self.addCleanup(lambda: FeedbackQualityTicket.objects.all().delete())
        self.response = FeedbackResponse(id=12, enrolment_id='', status='completed')
        self.ticket = dict(id=str(quality_ticket_id(12)), feedbackStorage='feedback', feedbackResponseId=12,
                           assignedTeam='Quality Team', status='open', timeline=[], replies=[],
                           lastUpdate='2026-11-29T09:00:00Z')
        self.portal = dict(pk=50, publicId='KBC-000050', status='Open', updatedAt='stamp', pending=None)

    def job(self, **changes):
        values = dict(response_id=12, ticket_id=quality_ticket_id(12), state='synced', ticket_data=self.ticket)
        return FeedbackQualityTicket.objects.create(**{**values, **changes})

    def test_general_read_and_save_use_exact_feedback_job_without_learner_record(self):
        self.job()
        cursor = MagicMock()
        cursor.__enter__.return_value = cursor
        cursor.fetchone.return_value = None
        connection = MagicMock()
        connection.cursor.return_value = cursor
        with patch.object(api, 'connections', {'enrolment': connection}):
            saved = api._read_local(self.response)
            saved['_qualityManagement'] = {'notes': [{'body': 'Staff only'}]}
            api._save_local(saved)
        self.assertEqual(FeedbackQualityTicket.objects.get().ticket_data['_qualityManagement']['notes'][0]['body'], 'Staff only')
        self.assertEqual(cursor.execute.call_count, 1)
        self.assertTrue(cursor.execute.call_args.args[0].startswith('SELECT'))

    def test_general_record_cannot_claim_another_feedback_response(self):
        with self.assertRaises(api.support.TicketError) as error:
            api._validate_owner({**self.ticket, 'feedbackResponseId': 99}, None, self.response)
        self.assertEqual(error.exception.status, 409)

    def test_general_batch_uses_actual_portal_status_without_learner_account(self):
        self.job()
        cursor = MagicMock()
        cursor.__enter__.return_value = cursor
        cursor.fetchall.return_value = []
        connection = MagicMock()
        connection.cursor.return_value = cursor
        with patch.object(api, 'connections', {'enrolment': connection}), \
                patch.object(api.FeedbackResponse.objects, 'filter') as responses, \
                patch.object(api, '_portal_rows', return_value={self.ticket['id']: {**self.portal, 'status': 'Closed'}}):
            responses.return_value.only.return_value = [self.response]
            result = api.summaries([{'responseId': 12}])
        self.assertEqual(result['12']['status'], 'Closed')

    def test_pending_creation_is_reported_even_before_any_ticket_record_exists(self):
        self.job(state='failed', ticket_data={}, error='Provider unavailable')
        cursor = MagicMock()
        cursor.__enter__.return_value = cursor
        cursor.fetchall.return_value = []
        connection = MagicMock()
        connection.cursor.return_value = cursor
        with patch.object(api, 'connections', {'enrolment': connection}), \
                patch.object(api.FeedbackResponse.objects, 'filter') as responses, patch.object(api, '_portal_rows', return_value={}), \
                patch('engagement_api.feedback._feedback_response_score', return_value=60):
            responses.return_value.only.return_value = [self.response]
            result = api.summaries([{'responseId': 12}])
        self.assertTrue(result['12']['automationPending'])
        self.assertEqual(result['12']['status'], 'Pending synchronization')
        self.assertEqual(result['12']['automationError'], 'Provider unavailable')

    def pending_batch(self):
        cursor = MagicMock()
        cursor.__enter__.return_value = cursor
        cursor.fetchall.return_value = []
        connection = MagicMock()
        connection.cursor.return_value = cursor
        with patch.object(api, 'connections', {'enrolment': connection}), \
                patch.object(api.FeedbackResponse.objects, 'filter') as responses, \
                patch.object(api, '_portal_rows', return_value={}):
            responses.return_value.only.return_value = [self.response]
            return api.summaries([{'responseId': 12}])

    def test_queued_positive_and_unscored_responses_are_not_pending_tickets(self):
        job = self.job(ticket_data={})
        for state in ('pending', 'failed'):
            job.state = state
            job.save()
            for score in (75, 90, 100, None):
                with self.subTest(state=state, score=score), \
                        patch('engagement_api.feedback._feedback_response_score', return_value=score):
                    self.assertEqual(self.pending_batch(), {})
        job.refresh_from_db()
        self.assertEqual(job.state, 'failed')  # Reads never consume or rewrite the job.
        self.assertEqual(job.attempts, 0)

    def test_queued_neutral_and_negative_responses_remain_pending_tickets(self):
        job = self.job(ticket_data={})
        for state in ('pending', 'failed'):
            job.state = state
            job.save()
            for score in (0, 49.99, 50, 74.99):
                with self.subTest(state=state, score=score), \
                        patch('engagement_api.feedback._feedback_response_score', return_value=score):
                    self.assertTrue(self.pending_batch()['12']['automationPending'])

    def test_pending_detail_uses_the_same_classification_rule_as_the_batch(self):
        self.job(state='pending', ticket_data={})
        actor = SimpleNamespace(role='staff', is_active=True)
        for score, requires_ticket in ((90, False), (None, False), (60, True), (40, True)):
            with self.subTest(score=score), \
                    patch('login.permissions.authenticate_request', return_value=actor), \
                    patch('login.permissions._accesses_of', return_value=frozenset({'curriculum'})), \
                    patch.object(api.FeedbackResponse.objects, 'filter') as responses, \
                    patch.object(api, '_read_local', return_value=None), \
                    patch.object(api, '_eligible_assignees', return_value=[]), \
                    patch('engagement_api.feedback._feedback_response_score', return_value=score):
                responses.return_value.exclude.return_value.first.return_value = self.response
                result = api.detail(RequestFactory().get('/quality-tickets/12/'), 12)
                self.assertEqual(result.status_code, 200)
                ticket = json.loads(result.content)['ticket']
                self.assertEqual(ticket is not None, requires_ticket)

    def test_existing_ticket_is_retained_when_response_becomes_positive_during_sync(self):
        self.job(state='failed', ticket_data={**self.ticket, '_responseClassification': 'positive'})
        with patch('engagement_api.feedback._feedback_response_score', return_value=90):
            result = self.pending_batch()
        self.assertTrue(result['12']['automationPending'])

    def test_pending_version_is_invalidated_by_another_attempt(self):
        job = self.job(state='failed', ticket_data={})
        previous = api.pending_summary(job)['version']
        job.attempts += 1
        job.updated_at = timezone.now()
        self.assertNotEqual(previous, api.pending_summary(job)['version'])

    def test_pending_creation_sync_retries_the_original_job_and_returns_actual_status(self):
        job = self.job(state='failed', ticket_data={})
        body = dict(action='sync', requestId=str(uuid4()), expectedVersion=api.pending_summary(job)['version'])
        actor = SimpleNamespace(pk=7)
        with patch('engagement_api.quality_ticket_automation.process_response', return_value='synced') as process, \
                patch.object(api, '_read_local', return_value=self.ticket), \
                patch.object(api, '_portal_rows', return_value={self.ticket['id']: self.portal}):
            result = api.update(self.response, body, actor)
        process.assert_called_once_with(12)
        self.assertEqual(result['publicId'], 'KBC-000050')
        self.assertFalse(result['syncPending'])

    def test_absent_automation_table_does_not_query_missing_jobs_for_unlinked_response(self):
        cursor = MagicMock()
        cursor.__enter__.return_value = cursor
        cursor.fetchone.return_value = None
        connection = MagicMock()
        connection.cursor.return_value = cursor
        with patch.object(api, 'connections', {'enrolment': connection}), \
                patch.object(api, 'automation_schema_ready', return_value=False), \
                patch.object(FeedbackQualityTicket.objects, 'filter') as jobs:
            self.assertIsNone(api._read_local(self.response))
        jobs.assert_not_called()


class PortalReadTests(unittest.TestCase):
    def test_read_is_scoped_and_decodes_django_json_text_without_writes(self):
        cursor = MagicMock()
        cursor.__enter__.return_value = cursor
        cursor.fetchall.return_value = [('ticket-1', 50, 'KBC-000050', 'Open', 'Quality Team', 'stamp', '{"requestId":"request-1"}')]
        connections = MagicMock()
        connections.databases = {'assistant_conversations': {}}
        connections.__getitem__.return_value.cursor.return_value = cursor
        with patch.object(api, 'connections', connections):
            result = api._portal_rows(['ticket-1'], lock=True)
        query, params = cursor.execute.call_args.args
        self.assertTrue(query.startswith('SELECT '))
        self.assertIn("WHERE metadata->>'lms_ticket_id'=ANY(%s) FOR UPDATE", query)
        self.assertEqual(params, [['ticket-1']])
        self.assertEqual(result['ticket-1']['pending']['requestId'], 'request-1')

    def test_duplicate_or_wrong_team_portal_identity_is_omitted_per_row(self):
        row = ('ticket-1', 50, 'KBC-000050', 'Open', 'Quality Team', 'stamp', None)
        good = ('ticket-2', 51, 'KBC-000051', 'Open', 'Quality Team', 'stamp', None)
        for rows in ([row, row, good], [(*row[:4], 'Other Team', *row[5:]), good], [row, (*row[:4], 'Other Team', *row[5:]), good]):
            cursor = MagicMock()
            cursor.__enter__.return_value = cursor
            cursor.fetchall.return_value = rows
            connections = MagicMock()
            connections.databases = {'assistant_conversations': {}}
            connections.__getitem__.return_value.cursor.return_value = cursor
            with self.subTest(rows=len(rows)), patch.object(api, 'connections', connections):
                result = api._portal_rows(['ticket-1', 'ticket-2'])
            self.assertNotIn('ticket-1', result)
            self.assertEqual(result['ticket-2']['publicId'], 'KBC-000051')

    def test_one_bad_ticket_does_not_fail_the_batch(self):
        FeedbackQualityTicket.objects.all().delete()
        self.addCleanup(lambda: FeedbackQualityTicket.objects.all().delete())
        good, bad = SimpleNamespace(pk=12, enrolment_id='34'), SimpleNamespace(pk=13, enrolment_id='35')
        tickets = [(dict(id=str(quality_ticket_id(12)), assignedTeam='Quality Team', status='open'), 34),
                   (dict(id=str(quality_ticket_id(13)), assignedTeam='Quality Team', status='open'), 99),  # wrong owner
                   ]
        cursor = MagicMock()
        cursor.__enter__.return_value = cursor
        cursor.fetchall.return_value = [(ticket, owner) for ticket, owner in tickets]
        connection = MagicMock()
        connection.cursor.return_value = cursor
        portal = {str(quality_ticket_id(12)): dict(pk=1, publicId='KBC-1', status='Open', updatedAt='s', pending=None)}
        with patch.object(api, 'connections', {'enrolment': connection}), \
                patch.object(api.FeedbackResponse.objects, 'filter') as responses, \
                patch.object(api, '_portal_rows', return_value=portal):
            responses.return_value.only.return_value = [good, bad]
            result = api.summaries([{'responseId': 12}, {'responseId': 13}])
        self.assertEqual(result['12']['status'], 'Open')
        self.assertEqual(result['13']['status'], 'unavailable')
        self.assertIn('does not match', result['13']['error'])


class AssigneeEligibilityTests(unittest.TestCase):
    def test_only_curriculum_or_super_admin_staff_are_assignable(self):
        from learner_api.models import StaffUser
        accounts = [SimpleNamespace(pk=1, subject_id=11), SimpleNamespace(pk=2, subject_id=12),
                    SimpleNamespace(pk=3, subject_id=13), SimpleNamespace(pk=4, subject_id=14)]
        rows = [SimpleNamespace(pk=11, access='curriculum'), SimpleNamespace(pk=12, access='support'),
                SimpleNamespace(pk=13, access='super-admin')]
        staff = MagicMock()
        staff.filter.return_value.only.return_value = rows
        with patch.object(api.LoginAccount.objects, 'filter') as login, patch.object(StaffUser, 'objects', staff), \
                patch('login.identity.accesses_for_staff', side_effect=lambda row: frozenset({row.access})):
            login.return_value.order_by.return_value = accounts
            self.assertEqual([account.pk for account in api._eligible_assignees()], [1, 3])


class EscalationEndpointTests(unittest.TestCase):
    def test_manual_create_requires_curriculum_access(self):
        from . import feedback
        factory = RequestFactory()
        for grants, allowed in [({'support'}, False), ({'curriculum'}, True)]:
            actor = SimpleNamespace(role='staff', is_active=True)
            request = factory.post('/responses/12/quality-ticket/')
            request._dont_enforce_csrf_checks = True
            with self.subTest(grants=grants), patch('login.permissions.authenticate_request', return_value=actor), \
                    patch('login.permissions._accesses_of', return_value=frozenset(grants)), \
                    patch.object(feedback.FeedbackResponse.objects, 'select_related') as responses, \
                    patch.object(feedback, 'ensure_quality_ticket_for_response', return_value=None) as create:
                responses.return_value.get.return_value = SimpleNamespace(id=12, form=SimpleNamespace(title='Form'))
                result = feedback.response_quality_ticket(request, 12)
            self.assertEqual(result.status_code == 403, not allowed)
            self.assertEqual(create.called, allowed)
