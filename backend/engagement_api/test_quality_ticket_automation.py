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

from django.db import transaction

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

    def test_capture_is_durable_before_provider_attempt_and_reuses_one_job(self):
        with patch.object(automation, 'process_response') as process:
            with transaction.atomic():
                automation.response_saved(FeedbackResponse, response(), 'default', update_fields={'status'})
                self.assertEqual(FeedbackQualityTicket.objects.count(), 1)
                process.assert_not_called()
            process.assert_called_once_with(12, using='default')
            automation.response_saved(FeedbackResponse, response(), 'default', update_fields={'status'})
        self.assertEqual(FeedbackQualityTicket.objects.count(), 1)
        self.assertEqual(FeedbackQualityTicket.objects.get().ticket_id, quality_ticket_id(12))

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
