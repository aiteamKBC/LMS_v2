"""Future submissions, anonymous/guest ownership and closure reconciliation.

Run through run_quality_ticket_tests: only an explicitly provisioned memory
SQLite job table is written. Ticketing, learner accounts and transport are mocked.
"""
from contextlib import nullcontext
from copy import deepcopy
from datetime import datetime, timezone as utc
import json
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from django.db import DatabaseError, transaction
from django.test import RequestFactory
from django.utils import timezone

from learner_api import assistant_conversations as portal
from learner_api.support_tickets import TicketError
from . import feedback, quality_ticket_automation as automation
from .models import FeedbackForm, FeedbackQualityTicket, FeedbackResponse
from .quality_tickets import quality_ticket_id


def response(**changes):
    form = FeedbackForm(id=10, title='Synthetic form', anonymous_responses=False)
    data = dict(id=12, form=form, learner_id='34', learner_name='Synthetic respondent',
                status='completed', submitted_at=datetime(2026, 11, 29, 9, tzinfo=utc.utc))
    data.update(changes)
    return FeedbackResponse(**data)


class CreationPolicyTests(unittest.TestCase):
    def test_existing_score_bands_only_create_for_neutral_and_negative(self):
        for score, should_create in [(0, True), (49.99, True), (50, True), (74.99, True), (75, False), (100, False), (None, False)]:
            with self.subTest(score=score), patch.object(feedback, '_feedback_response_score', return_value=score), \
                    patch.object(feedback, 'connections') as connections, \
                    patch.object(feedback, 'account_for_subject') as accounts, \
                    patch.object(feedback.support_tickets, 'create_staff_ticket', return_value={'id': str(quality_ticket_id(12))}) as create:
                connections.databases = {'assistant_conversations': {}}
                saved = feedback.ensure_quality_ticket_for_response(response())
                self.assertEqual(saved is not None, should_create)
                self.assertEqual(create.call_count, int(should_create))
                if should_create:
                    self.assertEqual(create.call_args.kwargs['ticket']['id'], str(quality_ticket_id(12)))
                    accounts.assert_called_once_with('learner', 34)

    def test_drafts_never_create_tickets_or_score_incomplete_answers(self):
        with patch.object(feedback, '_feedback_response_score') as score, patch.object(feedback, 'account_for_subject') as accounts:
            self.assertIsNone(feedback.ensure_quality_ticket_for_response(response(status='in_progress')))
        score.assert_not_called()
        accounts.assert_not_called()

    def test_anonymous_feedback_does_not_copy_learner_identity_or_private_meeting_title(self):
        item = response(form=FeedbackForm(id=10, title='Anonymous feedback', anonymous_responses=True))
        with patch.object(feedback, '_feedback_response_score', return_value=60), patch.object(feedback, 'connections') as connections, \
                patch.object(feedback, 'account_for_subject') as accounts, patch.object(automation, 'create_general_ticket', return_value={}) as general:
            connections.databases = {'assistant_conversations': {}}
            feedback.ensure_quality_ticket_for_response(item)
        accounts.assert_not_called()
        description = general.call_args.kwargs['ticket']['description']
        self.assertNotIn('Synthetic respondent', description)
        self.assertIn('Anonymous respondent', description)
        self.assertIn('Neutral feedback response', description)

    def test_identified_guest_uses_general_ticket_without_a_learner_account(self):
        with patch.object(feedback, '_feedback_response_score', return_value=30), patch.object(feedback, 'connections') as connections, \
                patch.object(feedback, 'account_for_subject') as accounts, patch.object(automation, 'create_general_ticket', return_value={}) as general:
            connections.databases = {'assistant_conversations': {}}
            feedback.ensure_quality_ticket_for_response(response(learner_id='guest:4'))
        accounts.assert_not_called()
        general.assert_called_once()

    def test_employer_review_never_becomes_a_learner_owned_ticket(self):
        for item in (response(form=FeedbackForm(id=10, title='Employer review', anonymous_responses=False,
                                                form_type='post_progress_review_employer')),
                     response(employer_review_delivery_id=5)):
            with self.subTest(form_type=item.form.form_type), patch.object(feedback, '_feedback_response_score', return_value=20), \
                    patch.object(feedback, 'connections') as connections, \
                    patch.object(feedback, 'account_for_subject') as accounts, \
                    patch.object(automation, 'create_general_ticket', return_value={}) as general, \
                    patch.object(feedback.support_tickets, 'create_staff_ticket') as learner_ticket:
                connections.databases = {'assistant_conversations': {}}
                feedback.ensure_quality_ticket_for_response(item)
            accounts.assert_not_called()
            learner_ticket.assert_not_called()
            general.assert_called_once()

    def test_test_forms_never_create_tickets(self):
        item = response(form=FeedbackForm(id=10, title='Survey ( t )', anonymous_responses=False))
        with patch.object(feedback, '_feedback_response_score', return_value=10) as score:
            self.assertIsNone(feedback.ensure_quality_ticket_for_response(item))
        score.assert_not_called()

    def test_general_creation_refuses_before_the_table_exists(self):
        with patch.object(automation, 'automation_schema_ready', return_value=False), \
                patch.object(FeedbackQualityTicket.objects, 'using') as jobs, self.assertRaises(TicketError) as error:
            automation.create_general_ticket(response(), ticket={'id': 'x'}, actor='Reviewer')
        self.assertEqual(error.exception.status, 503)
        jobs.assert_not_called()

    def test_numeric_learner_without_login_account_uses_general_ticket(self):
        with patch.object(feedback, '_feedback_response_score', return_value=60), patch.object(feedback, 'connections') as connections, \
                patch.object(feedback, 'account_for_subject', return_value=None), \
                patch.object(automation, 'create_general_ticket', return_value={}) as general, \
                patch.object(feedback.support_tickets, 'create_staff_ticket') as learner_ticket:
            connections.databases = {'assistant_conversations': {}}
            feedback.ensure_quality_ticket_for_response(response())
        general.assert_called_once()
        learner_ticket.assert_not_called()


class DurableJobTests(unittest.TestCase):
    def setUp(self):
        FeedbackQualityTicket.objects.all().delete()
        self.addCleanup(lambda: FeedbackQualityTicket.objects.all().delete())

    def test_capture_is_rolled_back_with_a_failed_submission(self):
        with patch.object(automation, 'process_response') as process:
            with self.assertRaises(ValueError):
                with transaction.atomic():
                    automation.response_saved(FeedbackResponse, response(), 'default', update_fields={'status'})
                    raise ValueError('Synthetic submission rollback')
            process.assert_not_called()
        self.assertEqual(FeedbackQualityTicket.objects.count(), 0)

    def test_capture_only_queues_and_never_runs_remote_creation_in_the_submit_request(self):
        with patch.object(automation, 'process_response') as process:
            with transaction.atomic():
                automation.response_saved(FeedbackResponse, response(), 'default', update_fields={'status'})
                self.assertEqual(FeedbackQualityTicket.objects.count(), 1)
            automation.response_saved(FeedbackResponse, response(), 'default', update_fields={'status'})
        process.assert_not_called()
        self.assertEqual(FeedbackQualityTicket.objects.count(), 1)
        job = FeedbackQualityTicket.objects.get()
        self.assertEqual(job.ticket_id, quality_ticket_id(12))
        self.assertEqual(job.state, 'pending')

    def test_missing_automation_table_never_fails_the_submission(self):
        with patch.object(automation, 'automation_schema_ready', return_value=False), \
                patch.object(FeedbackQualityTicket.objects, 'using') as jobs:
            automation.response_saved(FeedbackResponse, response(), 'default', update_fields={'status'})
        jobs.assert_not_called()
        with patch.object(automation, 'automation_schema_ready', side_effect=DatabaseError('Synthetic offline')):
            automation.response_saved(FeedbackResponse, response(), 'default', update_fields={'status'})
        self.assertEqual(FeedbackQualityTicket.objects.count(), 0)

    def test_test_forms_are_never_queued(self):
        item = response(form=FeedbackForm(id=10, title='Pilot form (T)', anonymous_responses=False))
        automation.response_saved(FeedbackResponse, item, 'default', update_fields={'status'})
        self.assertEqual(FeedbackQualityTicket.objects.count(), 0)

    def test_resubmitting_a_synced_response_only_records_its_new_classification(self):
        ticket = {'id': str(quality_ticket_id(12)), 'status': 'open', '_qualityManagement': {'notes': [{'body': 'Keep'}]}}
        FeedbackQualityTicket.objects.create(response_id=12, ticket_id=quality_ticket_id(12), state='synced', ticket_data=ticket)
        with patch.object(feedback, '_feedback_response_score', return_value=90), patch.object(automation, 'process_response') as process:
            automation.response_saved(FeedbackResponse, response(), 'default', update_fields={'status'})
        process.assert_not_called()
        job = FeedbackQualityTicket.objects.get()
        self.assertEqual(job.state, 'synced')
        self.assertEqual(job.ticket_data['_responseClassification'], 'positive')
        self.assertEqual(job.ticket_data['_qualityManagement'], ticket['_qualityManagement'])

    def test_unexpected_failure_is_recorded_with_backoff_and_never_raises(self):
        FeedbackQualityTicket.objects.create(response_id=12, ticket_id=quality_ticket_id(12))
        with patch.object(automation.FeedbackResponse.objects, 'using') as query, \
                patch.object(feedback, 'ensure_quality_ticket_for_response', side_effect=KeyError('synthetic')):
            query.return_value.select_related.return_value.get.return_value = response()
            self.assertEqual(automation.process_response(12), 'failed')
        job = FeedbackQualityTicket.objects.get()
        self.assertEqual((job.state, job.attempts), ('failed', 1))
        self.assertGreater(job.next_attempt_at, timezone.now())
        self.assertIn('retried automatically', job.error)

    def test_worker_finishes_queued_positive_without_creating_a_ticket(self):
        FeedbackQualityTicket.objects.create(response_id=12, ticket_id=quality_ticket_id(12))
        with patch.object(automation.FeedbackResponse.objects, 'using') as query, \
                patch.object(feedback, '_feedback_response_score', return_value=90), \
                patch.object(feedback.support_tickets, 'create_staff_ticket') as learner_ticket, \
                patch.object(automation, 'create_general_ticket') as general_ticket:
            query.return_value.select_related.return_value.get.return_value = response()
            self.assertEqual(automation.process_response(12), 'not_required')
        learner_ticket.assert_not_called()
        general_ticket.assert_not_called()
        job = FeedbackQualityTicket.objects.get()
        self.assertEqual((job.state, job.attempts, job.ticket_data, job.error), ('not_required', 1, {}, ''))

    def test_retry_pending_continues_after_a_job_raises(self):
        for pk in (12, 13):
            FeedbackQualityTicket.objects.create(response_id=pk, ticket_id=quality_ticket_id(pk))
        with patch.object(automation, 'process_response', side_effect=[RuntimeError('boom'), 'synced']):
            self.assertEqual(automation.retry_pending(), {'synced': 1, 'not_required': 0, 'failed': 1, 'busy': 0})

    def test_read_only_updates_raw_fixtures_and_drafts_do_not_capture(self):
        with patch.object(automation, 'process_response'):
            automation.response_saved(FeedbackResponse, response(status='in_progress'), 'default')
            automation.response_saved(FeedbackResponse, response(), 'default', raw=True)
            automation.response_saved(FeedbackResponse, response(), 'default', update_fields={'updated_at'})
        self.assertEqual(FeedbackQualityTicket.objects.count(), 0)

    def test_retry_survives_provider_failure_and_never_mints_a_second_uuid(self):
        job = FeedbackQualityTicket.objects.create(response_id=12, ticket_id=quality_ticket_id(12))
        with patch.object(automation.FeedbackResponse.objects, 'using') as query, \
                patch.object(feedback, 'ensure_quality_ticket_for_response', side_effect=TicketError('Synthetic provider unavailable', 503)):
            query.return_value.select_related.return_value.get.return_value = response()
            self.assertEqual(automation.process_response(12), 'failed')
        job.refresh_from_db()
        self.assertEqual(job.state, 'failed')
        self.assertEqual(job.attempts, 1)
        FeedbackQualityTicket.objects.filter(pk=12).update(next_attempt_at=datetime(2020, 1, 1, tzinfo=utc.utc))
        with patch.object(automation.FeedbackResponse.objects, 'using') as query, \
                patch.object(feedback, 'ensure_quality_ticket_for_response', return_value={'id': str(quality_ticket_id(12))}) as create:
            query.return_value.select_related.return_value.get.return_value = response()
            self.assertEqual(automation.retry_pending()['synced'], 1)
            self.assertIsNone(automation.process_response(12))
            create.assert_called_once()
        job.refresh_from_db()
        self.assertEqual(job.ticket_id, quality_ticket_id(12))
        self.assertEqual(job.state, 'synced')
        self.assertEqual(job.attempts, 2)

    def test_pending_scan_never_backfills_old_feedback(self):
        with patch.object(automation, 'process_response') as process, patch.object(automation.FeedbackResponse.objects, 'using') as responses:
            self.assertEqual(automation.retry_pending()['synced'], 0)
        responses.assert_not_called()
        process.assert_not_called()

    def test_general_ticket_keeps_its_identity_after_a_failed_external_copy(self):
        item = response(form=FeedbackForm(id=10, title='Anonymous form', anonymous_responses=True))
        ticket = dict(id=str(quality_ticket_id(12)), title='Quality review', description='Anonymous feedback', category='Learning Support', priority='high')
        with patch.object(portal, 'record_general_quality_ticket', side_effect=portal.AssistantConversationSyncError('Synthetic unavailable')):
            with self.assertRaises(TicketError):
                automation.create_general_ticket(item, ticket=ticket, actor='Automation')
        first = FeedbackQualityTicket.objects.get().ticket_data
        with patch.object(portal, 'record_general_quality_ticket') as create:
            saved = automation.create_general_ticket(item, ticket=ticket, actor='Automation')
        self.assertEqual(saved, first)
        self.assertEqual(saved['requester'], 'Anonymous respondent')
        self.assertEqual(FeedbackQualityTicket.objects.count(), 1)
        create.assert_called_once_with(ticket=first)


class GeneralPortalTests(unittest.TestCase):
    def test_general_creation_never_creates_fake_learner_and_guards_nullable_schema(self):
        for nullable in ('YES', 'NO'):
            cursor = MagicMock()
            cursor.__enter__.return_value = cursor
            cursor.fetchall.return_value = [('learner_id', nullable), ('submitted_for_learner_id', nullable)]
            cursor.fetchone.return_value = (101,)
            connections = MagicMock()
            connections.databases = {'assistant_conversations': {}}
            connections.__getitem__.return_value.cursor.return_value = cursor
            ticket = dict(id=str(quality_ticket_id(12)), title='Quality review', description='Anonymous feedback', category='Learning Support', priority='high', anonymous=True)
            with self.subTest(nullable=nullable), patch.object(portal, 'connections', connections), \
                    patch.object(portal.transaction, 'atomic', side_effect=lambda **_: nullcontext()), \
                    patch.object(portal, '_find_existing_portal_ticket', return_value=None):
                if nullable == 'NO':
                    with self.assertRaises(portal.AssistantConversationSyncError):
                        portal.record_general_quality_ticket(ticket=ticket)
                else:
                    portal.record_general_quality_ticket(ticket=ticket)
            inserts = [(args[0], args[1]) for args, _ in cursor.execute.call_args_list if args[0].startswith('INSERT')]
            self.assertEqual(len(inserts), int(nullable == 'YES'))
            for sql, params in inserts:
                self.assertIn('NULL', sql)
                self.assertNotIn('INSERT INTO public.learners', sql)
                self.assertEqual(json.loads(params[5])['requester_role'], 'anonymous')

    def test_existing_general_ticket_is_not_reopened(self):
        cursor = MagicMock()
        cursor.__enter__.return_value = cursor
        connections = MagicMock()
        connections.databases = {'assistant_conversations': {}}
        connections.__getitem__.return_value.cursor.return_value = cursor
        with patch.object(portal, 'connections', connections), patch.object(portal.transaction, 'atomic', side_effect=lambda **_: nullcontext()), \
                patch.object(portal, '_find_existing_portal_ticket', return_value=(101, 'KBC-000101')):
            portal.record_general_quality_ticket(ticket={'id': str(quality_ticket_id(12))})
        self.assertFalse(any(args[0].startswith(('INSERT', 'UPDATE')) for args, _ in cursor.execute.call_args_list))


class ClosureSynchronizationTests(unittest.TestCase):
    def test_remote_closure_merges_without_erasing_notes_assignment_or_reply_history(self):
        ticket = dict(status='open', assignedTo='Reviewer', replies=[{'body': 'Existing reply'}], timeline=[],
                      _qualityManagement={'notes': [{'body': 'Internal note'}]})
        before = deepcopy(ticket)
        remote = {'status': 'Closed', 'pending': None}
        self.assertTrue(automation._apply_remote_closure(ticket, remote))
        self.assertEqual(ticket['status'], 'closed')
        for field in ('assignedTo', 'replies', '_qualityManagement'):
            self.assertEqual(ticket[field], before[field])
        self.assertFalse(automation._apply_remote_closure(ticket, remote))
        self.assertEqual(len(ticket['timeline']), 1)

    def test_external_closure_acknowledges_partial_status_write(self):
        ticket = dict(status='open', timeline=[], _qualityManagement={'notes': [{'body': 'Newer note'}]})
        remote = {'status': 'Closed', 'pending': {'requestId': 'request-1', 'hash': 'request-hash', 'status': 'Closed'}}
        automation._apply_remote_closure(ticket, remote)
        self.assertEqual(ticket['_qualityManagement']['requests']['request-1'], 'request-hash')
        self.assertEqual(ticket['_qualityManagement']['notes'][0]['body'], 'Newer note')

    def test_reconciliation_rechecks_status_and_only_writes_the_exact_linked_ticket(self):
        from . import quality_ticket_management as management
        for second_status, writes in [('Closed', 1), ('Open', 0)]:
            ticket = dict(id=str(quality_ticket_id(12)), assignedTeam='Quality Team', status='open', timeline=[])
            cursor = MagicMock()
            cursor.__enter__.return_value = cursor
            cursor.fetchall.return_value = [(ticket, 34)]
            cursor.fetchone.return_value = (ticket, 34)
            connections = MagicMock()
            connections.__getitem__.return_value.cursor.return_value = cursor
            with self.subTest(second_status=second_status), patch.object(automation, 'connections', connections), \
                    patch.object(automation.transaction, 'atomic', side_effect=lambda **_: nullcontext()), \
                    patch.object(FeedbackQualityTicket.objects, 'exclude') as jobs, \
                    patch.object(management, '_portal_rows', side_effect=[{ticket['id']: {'status': 'Closed'}}, {ticket['id']: {'status': second_status}}]), \
                    patch.object(management, '_save_local') as save:
                jobs.return_value.order_by.return_value.select_related.return_value.only.return_value.__getitem__.return_value = [
                    SimpleNamespace(response_id=12, ticket_id=quality_ticket_id(12), ticket_data=ticket,
                                    response=SimpleNamespace(learner_id='34'))]
                result = automation.reconcile_closures(limit=100)
                self.assertEqual(result['closedSynced'], writes)
                self.assertEqual(save.call_count, writes)
                if writes:
                    self.assertEqual(save.call_args.args[0]['id'], str(quality_ticket_id(12)))

    def test_unlinked_quality_tickets_are_not_scanned_or_changed(self):
        from . import quality_ticket_management as management
        with patch.object(automation, 'connections') as connections, patch.object(management, '_portal_rows', return_value={}), \
                patch.object(FeedbackQualityTicket.objects, 'exclude') as jobs, \
                patch.object(management, '_save_local') as save:
            jobs.return_value.order_by.return_value.select_related.return_value.only.return_value.__getitem__.return_value = []
            self.assertEqual(automation.reconcile_closures()['scanned'], 0)
        connections.__getitem__.assert_not_called()
        save.assert_not_called()


class SupportClosureSynchronizationTests(unittest.TestCase):
    def setUp(self):
        from learner_api import support_tickets
        self.support = support_tickets
        self.ticket = dict(id=str(quality_ticket_id(12)), status='open', assignedTeam='Quality Team',
                           timeline=[], replies=[{'body': 'Keep reply'}], assignedTo='Synthetic reviewer',
                           _qualityManagement={'notes': [{'body': 'Keep private note'}]})
        self.cursor = MagicMock()
        self.cursor.__enter__.return_value = self.cursor
        self.cursor.fetchone.return_value = (self.ticket, 34)
        connection = MagicMock()
        connection.cursor.return_value = self.cursor
        self.connection = connection

    def close(self, *, staff=True, expected='open'):
        with patch.object(self.support, 'connections', {'enrolment': self.connection}), \
                patch.object(self.support.transaction, 'atomic', side_effect=lambda **_: nullcontext()), \
                patch.object(self.support.files, 'upload_session', side_effect=lambda: nullcontext()):
            return self.support.detail(RequestFactory().post('/support/queue/'),
                SimpleNamespace(pk=7, display_name='Synthetic support'),
                dict(action='status', status='closed', expectedStatus=expected), self.ticket['id'], staff=staff)

    def test_support_close_updates_the_existing_portal_copy_and_preserves_other_fields(self):
        before = deepcopy(self.ticket)
        with patch.object(FeedbackResponse.objects, 'filter') as responses, \
                patch.object(portal, 'close_open_quality_ticket', return_value='Closed') as close:
            responses.return_value.values_list.return_value = [12]
            self.close()
        responses.assert_called_once_with(learner_id='34', status='completed')
        close.assert_called_once_with(ticket_id=self.ticket['id'], include_pending=True)
        self.assertEqual(self.ticket['status'], 'closed')
        for key in ('id', 'replies', 'assignedTo', '_qualityManagement'):
            self.assertEqual(self.ticket[key], before[key])
        self.assertEqual(len(self.ticket['timeline']), 1)
        self.assertTrue(any(args[0].startswith('UPDATE') for args, _ in self.cursor.execute.call_args_list))

    def test_missing_or_failed_remote_close_does_not_report_local_success(self):
        for outcome in ('Pending', portal.AssistantConversationSyncError('Provider unavailable')):
            with self.subTest(outcome=type(outcome).__name__), \
                    patch.object(FeedbackResponse.objects, 'filter') as responses, \
                    patch.object(portal, 'close_open_quality_ticket') as close:
                responses.return_value.values_list.return_value = [12]
                if isinstance(outcome, Exception):
                    close.side_effect = outcome
                else:
                    close.return_value = outcome
                with self.assertRaises(TicketError) as error:
                    self.close()
                self.assertEqual(error.exception.status, 503)
                self.assertEqual(self.ticket['status'], 'open')
                self.assertFalse(any(args[0].startswith('UPDATE') for args, _ in self.cursor.execute.call_args_list))

    def test_unrelated_quality_ticket_and_other_learner_do_not_close_portal_tickets(self):
        for owned_responses in ([], [99]):
            with self.subTest(owned_responses=owned_responses), \
                    patch.object(FeedbackResponse.objects, 'filter') as responses, \
                    patch.object(portal, 'close_open_quality_ticket') as close:
                self.ticket['status'] = 'open'
                responses.return_value.values_list.return_value = owned_responses
                self.close()
                close.assert_not_called()
                self.assertEqual(self.ticket['status'], 'closed')

    def test_ordinary_support_ticket_does_not_access_feedback_or_portal(self):
        self.ticket['assignedTeam'] = 'LMS Support'
        with patch.object(FeedbackResponse.objects, 'filter') as responses, \
                patch.object(portal, 'close_open_quality_ticket') as close:
            self.close()
        responses.assert_not_called()
        close.assert_not_called()

    def test_stale_status_or_learner_action_cannot_close_either_store(self):
        for staff, expected in ((True, 'in-progress'), (False, 'open')):
            with self.subTest(staff=staff), patch.object(portal, 'close_open_quality_ticket') as close, \
                    self.assertRaises(TicketError):
                self.close(staff=staff, expected=expected)
            close.assert_not_called()
            self.assertEqual(self.ticket['status'], 'open')

    def test_support_endpoint_keeps_its_staff_permissions(self):
        for role, grants in (('learner', {'support'}), ('staff', {'curriculum'})):
            with self.subTest(role=role), \
                    patch('learner_api.support_tickets.authenticate_request', return_value=SimpleNamespace(role=role, is_active=True)), \
                    patch('learner_api.support_tickets._accesses_of', return_value=grants), \
                    patch.object(portal, 'close_open_quality_ticket') as close:
                request = RequestFactory().post('/support/queue/', data=json.dumps(dict(action='status', status='closed', expectedStatus='open')),
                                                content_type='application/json')
                request._dont_enforce_csrf_checks = True
                result = self.support.staff_ticket(request, ticket_id=self.ticket['id'])
                self.assertEqual(result.status_code, 403)
                close.assert_not_called()

    def test_pending_portal_ticket_closes_only_for_explicit_support_action(self):
        for include_pending, expected in ((False, 'Pending'), (True, 'Closed')):
            cursor = MagicMock()
            cursor.__enter__.return_value = cursor
            cursor.fetchall.return_value = [(50, 'Pending', 'Quality Team')]
            connections = MagicMock()
            connections.databases = {'assistant_conversations': {}}
            connections.__getitem__.return_value.cursor.return_value = cursor
            with self.subTest(include_pending=include_pending), patch.object(portal, 'connections', connections), \
                    patch.object(portal.transaction, 'atomic', side_effect=lambda **_: nullcontext()):
                status = portal.close_open_quality_ticket(ticket_id=self.ticket['id'], include_pending=include_pending)
            self.assertEqual(status, expected)
            writes = [args for args, _ in cursor.execute.call_args_list if args[0].startswith('UPDATE')]
            self.assertEqual(len(writes), int(include_pending))
            if writes:
                self.assertEqual(writes[0][1], [50, 'Pending'])


class ReconciliationToleranceTests(unittest.TestCase):
    def jobs(self, ids):
        return [SimpleNamespace(response_id=pk, ticket_id=quality_ticket_id(pk),
                                ticket_data=dict(id=str(quality_ticket_id(pk)), assignedTeam='Quality Team', status='open', timeline=[]),
                                response=SimpleNamespace(learner_id='34')) for pk in ids]

    def run_pass(self, rows, lock):
        from . import quality_ticket_management as management
        closed = {str(quality_ticket_id(row.response_id)): {'status': 'Closed'} for row in rows}
        with patch.object(FeedbackQualityTicket.objects, 'exclude') as jobs, \
                patch.object(management, '_portal_rows', return_value=closed), \
                patch.object(automation.transaction, 'atomic', side_effect=lambda **_: nullcontext()), \
                patch.object(automation, '_lock_local', side_effect=lock), \
                patch.object(management, '_save_local') as save:
            jobs.return_value.order_by.return_value.select_related.return_value.only.return_value.__getitem__.return_value = rows
            return automation.reconcile_closures(limit=100), save

    def test_changed_identity_is_skipped_and_the_rest_are_synced(self):
        rows = self.jobs([12, 13])
        rows[0].ticket_data = {**rows[0].ticket_data, 'id': str(quality_ticket_id(99))}
        result, save = self.run_pass(rows, lambda previous, _: deepcopy(previous))
        self.assertEqual((result['closedSynced'], result['skipped']), (1, 1))
        self.assertEqual(save.call_args.args[0]['id'], str(quality_ticket_id(13)))

    def test_lock_failure_on_one_ticket_does_not_stop_the_pass(self):
        rows = self.jobs([12, 13])
        outcomes = [TicketError('Synthetic owner changed', 409), deepcopy(rows[1].ticket_data)]

        def lock(previous, _):
            value = outcomes.pop(0)
            if isinstance(value, Exception):
                raise value
            return value
        result, save = self.run_pass(rows, lock)
        self.assertEqual((result['closedSynced'], result['skipped']), (1, 1))
        save.assert_called_once()

    def test_already_closed_ticket_does_not_acquire_a_local_lock(self):
        rows = self.jobs([12])
        rows[0].ticket_data['status'] = 'closed'
        result, save = self.run_pass(rows, AssertionError('Closed ticket was locked'))
        self.assertEqual((result['scanned'], result['closedSynced'], result['skipped']), (1, 0, 0))
        save.assert_not_called()

    def test_stale_pending_marker_is_cleared_by_adopting_portal_status(self):
        ticket = dict(status='closed', timeline=[], lastUpdate='a')
        row = {'status': 'Open', 'pending': {'requestId': 'r1', 'hash': 'h', 'status': 'Closed'}}
        self.assertTrue(automation._merge_remote(ticket, row))
        self.assertEqual(ticket['status'], 'open')
        self.assertEqual(ticket['_qualityManagement']['requests'], {'r1': 'h'})
        self.assertFalse(automation._merge_remote(ticket, row))

    def test_reconcile_all_pages_through_every_ticket(self):
        pages = [{'scanned': 2, 'closedSynced': 1, 'unavailable': 0, 'skipped': 0, 'nextCursor': 'b'},
                 {'scanned': 1, 'closedSynced': 0, 'unavailable': 1, 'skipped': 0, 'nextCursor': ''}]
        legacy = {'scanned': 1, 'closedSynced': 1, 'unavailable': 0, 'skipped': 1, 'nextCursor': ''}
        with patch.object(automation, 'reconcile_closures', side_effect=pages) as jobs, \
                patch.object(automation, 'reconcile_legacy_closures', return_value=legacy) as old:
            result = automation.reconcile_all(limit=2)
        self.assertEqual([call.kwargs['after_id'] for call in jobs.call_args_list], ['', 'b'])
        old.assert_called_once_with(limit=2, after_id='')
        self.assertEqual(result, {'scanned': 4, 'closedSynced': 2, 'unavailable': 1, 'skipped': 1, 'pages': 3})

    def test_legacy_pass_only_admits_tickets_proven_by_the_owners_responses(self):
        good, forged = str(quality_ticket_id(12)), str(quality_ticket_id(77))
        rows = [(good, {'id': good, 'assignedTeam': 'Quality Team'}, 34),
                (forged, {'id': forged, 'assignedTeam': 'Quality Team'}, 34)]
        cursor = MagicMock()
        cursor.__enter__.return_value = cursor
        cursor.fetchall.return_value = rows
        connections = MagicMock()
        connections.__getitem__.return_value.cursor.return_value = cursor
        with patch.object(automation, 'connections', connections), \
                patch.object(automation.FeedbackResponse.objects, 'filter') as responses, \
                patch.object(automation, '_reconcile_candidates', return_value=(0, 0, 0)) as reconcile:
            responses.return_value.values_list.return_value = [(12, '34')]
            automation.reconcile_legacy_closures(limit=100)
        self.assertEqual([ticket['id'] for ticket, _ in reconcile.call_args.args[0]], [good])


class EmailClosureTests(unittest.TestCase):
    def setUp(self):
        FeedbackQualityTicket.objects.all().delete()
        self.addCleanup(lambda: FeedbackQualityTicket.objects.all().delete())
        self.ticket = dict(id=str(quality_ticket_id(12)), feedbackStorage='feedback', feedbackResponseId=12, status='open', timeline=[])

    def test_general_ticket_is_closed_by_follow_up_email(self):
        from . import quality_tickets
        FeedbackQualityTicket.objects.create(response_id=12, ticket_id=quality_ticket_id(12), state='synced', ticket_data=self.ticket)
        with patch.object(portal, 'close_open_quality_ticket', return_value='Closed') as close:
            self.assertEqual(quality_tickets.close_response_ticket(response(learner_id='guest:4'), actor_name='Staff'), ('closed', ''))
        close.assert_called_once_with(ticket_id=str(quality_ticket_id(12)))
        self.assertEqual(FeedbackQualityTicket.objects.get().ticket_data['status'], 'closed')

    def test_not_open_and_missing_tickets_explain_why_nothing_closed(self):
        from . import quality_tickets
        FeedbackQualityTicket.objects.create(response_id=12, ticket_id=quality_ticket_id(12), state='synced', ticket_data=self.ticket)
        with patch.object(portal, 'close_open_quality_ticket', return_value='In Progress'):
            status, note = quality_tickets.close_response_ticket(response(learner_id='guest:4'), actor_name='Staff')
        self.assertEqual(status, 'not_required')
        self.assertIn('In Progress', note)
        FeedbackQualityTicket.objects.all().delete()
        with patch.object(quality_tickets.support_tickets, 'close_feedback_ticket', return_value=('no_ticket', None)):
            self.assertEqual(quality_tickets.close_response_ticket(response(), actor_name='Staff'),
                             ('not_required', quality_tickets.NO_TICKET_NOTE))
        with patch.object(quality_tickets.support_tickets, 'close_feedback_ticket', return_value=('not_open', 'resolved')):
            self.assertIn('resolved', quality_tickets.close_response_ticket(response(), actor_name='Staff')[1])
