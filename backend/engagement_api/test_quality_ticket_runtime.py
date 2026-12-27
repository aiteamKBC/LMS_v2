"""Automatic runtime tests: memory jobs only, no real worker threads or network."""
import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from django.db import transaction
from django.utils import timezone

from . import feedback, quality_ticket_automation as automation, quality_ticket_runtime as runtime
from .models import FeedbackQualityTicket, FeedbackResponse
from .quality_tickets import quality_ticket_id
from .test_quality_ticket_automation import response


class RuntimeTests(unittest.TestCase):
    def test_commands_and_test_settings_never_start_the_worker(self):
        for argv, test_mode, disabled in ((['manage.py', 'test'], False, False),
                (['manage.py', 'migrate'], False, False), (['manage.py', 'check'], False, False),
                (['manage.py', 'process_feedback_quality_tickets'], False, False),
                (['manage.py', 'runserver'], True, False), (['uvicorn'], False, True)):
            with self.subTest(argv=argv, test_mode=test_mode, disabled=disabled), \
                    patch.object(runtime.sys, 'argv', argv), \
                    patch.object(runtime, 'settings', SimpleNamespace(CHAT_TEST_MODE=test_mode)), \
                    patch.dict(runtime.os.environ, {'FEEDBACK_QUALITY_TICKET_WORKER': 'false' if disabled else 'true'}, clear=True), \
                    patch.object(runtime.threading, 'Thread') as thread:
                self.assertFalse(runtime.start_worker())
                thread.assert_not_called()

    def test_serving_process_starts_one_thread_and_can_replace_a_dead_thread(self):
        for previous in (None, SimpleNamespace(is_alive=lambda: False)):
            with self.subTest(previous=previous), patch.object(runtime, '_enabled', return_value=True), \
                    patch.object(runtime, '_thread', previous), patch.object(runtime.threading, 'Thread') as thread:
                thread.return_value.is_alive.return_value = True
                self.assertTrue(runtime.start_worker())
                self.assertTrue(runtime.start_worker())
                thread.assert_called_once_with(target=runtime._loop, name='feedback-quality-tickets', daemon=True)
                thread.return_value.start.assert_called_once()

    def test_failed_thread_start_keeps_jobs_retryable(self):
        with patch.object(runtime, '_enabled', return_value=True), patch.object(runtime, '_thread', None), \
                patch.object(runtime.threading, 'Thread', side_effect=RuntimeError('Synthetic unavailable thread')):
            self.assertFalse(runtime.start_worker())
            self.assertIsNone(runtime._thread)

    def test_missing_schema_performs_no_automation(self):
        with patch.object(runtime, 'automation_schema_ready', return_value=False), \
                patch.object(automation, 'retry_pending') as create, patch.object(automation, 'reconcile_closures') as close:
            self.assertEqual(runtime._pass(('', '')), ('', ''))
        create.assert_not_called()
        close.assert_not_called()

    def test_pass_creates_only_queued_jobs_and_advances_both_closure_cursors(self):
        with patch.object(runtime, 'automation_schema_ready', return_value=True), \
                patch.object(runtime, 'process_pending', side_effect=RuntimeError('No evidence')) as lecturers, \
                patch.object(automation, 'retry_pending') as create, \
                patch.object(automation, 'reconcile_closures', return_value={'nextCursor': 'next-job'}) as jobs, \
                patch.object(automation, 'reconcile_legacy_closures', return_value={'nextCursor': ''}) as legacy:
            self.assertEqual(runtime._pass(('job', 'legacy')), ('next-job', ''))
        lecturers.assert_called_once_with(limit=5)
        create.assert_called_once_with(limit=100)
        jobs.assert_called_once_with(limit=100, after_id='job')
        legacy.assert_called_once_with(limit=100, after_id='legacy')

    def test_failed_closure_page_does_not_block_other_pages_or_reset_its_cursor(self):
        with patch.object(runtime, 'automation_schema_ready', return_value=True), \
                patch.object(automation, 'retry_pending'), \
                patch.object(automation, 'reconcile_closures', side_effect=RuntimeError('Synthetic outage')), \
                patch.object(automation, 'reconcile_legacy_closures', return_value={'nextCursor': 'next-legacy'}):
            self.assertEqual(runtime._pass(('job', 'legacy')), ('job', 'next-legacy'))

    def test_loop_closes_thread_connections_and_retries_after_an_outage(self):
        with patch.object(runtime, '_pass', side_effect=RuntimeError('Synthetic database outage')), \
                patch.object(runtime, 'connections') as connections, patch.object(runtime, '_wake') as event:
            event.wait.side_effect = StopIteration
            with self.assertRaises(StopIteration):
                runtime._loop()
        connections.close_all.assert_called_once()
        event.clear.assert_called_once()
        event.wait.assert_called_once_with(30)

    def test_wsgi_starts_only_for_feedback_and_preserves_the_application_response(self):
        app = MagicMock(return_value=['unchanged response'])
        wrapped = runtime.FeedbackQualityWSGI(app)
        for path, starts in (('/engagement_api/feedback/insights/dashboard/', True),
                             ('/engagement_api/feedback/public/token/', True),
                             ('/health/', False), ('/curriculum_api/teams/', False)):
            with self.subTest(path=path), patch.object(runtime, 'start_worker') as start:
                environ, respond = {'PATH_INFO': path}, MagicMock()
                self.assertEqual(wrapped(environ, respond), ['unchanged response'])
                self.assertEqual(start.call_count, int(starts))
                app.assert_called_with(environ, respond)

    def test_asgi_preserves_http_and_websocket_without_starting_unrelated_workers(self):
        async def check():
            for scope, starts in (({'type': 'http', 'path': '/engagement_api/feedback/submit/'}, True),
                                   ({'type': 'websocket', 'path': '/engagement_api/feedback/submit/'}, False),
                                   ({'type': 'http', 'path': '/health/'}, False)):
                app, receive, send = AsyncMock(), AsyncMock(), AsyncMock()
                with self.subTest(scope=scope), patch.object(runtime, 'start_worker') as start:
                    await runtime.FeedbackQualityASGI(app)(scope, receive, send)
                    self.assertEqual(start.call_count, int(starts))
                    app.assert_awaited_once_with(scope, receive, send)
        asyncio.run(check())


class AutomaticSubmissionTests(unittest.TestCase):
    def setUp(self):
        FeedbackQualityTicket.objects.all().delete()
        self.addCleanup(lambda: FeedbackQualityTicket.objects.all().delete())

    def test_rollback_does_not_wake_the_worker(self):
        with patch.object(runtime, 'wake_worker') as wake:
            with self.assertRaises(ValueError), transaction.atomic():
                automation.response_saved(FeedbackResponse, response(), 'default', update_fields={'status'})
                raise ValueError('Synthetic rollback')
        wake.assert_not_called()
        self.assertFalse(FeedbackQualityTicket.objects.exists())

    def test_commit_automatically_processes_neutral_and_negative_but_not_positive(self):
        for score, expected in ((60, 'synced'), (40, 'synced'), (90, 'not_required')):
            FeedbackQualityTicket.objects.all().delete()
            item = response()
            with self.subTest(score=score), \
                    patch.object(runtime, 'wake_worker', side_effect=lambda: runtime._pass(('', ''))) as wake, \
                    patch.object(runtime, 'automation_schema_ready', return_value=True), \
                    patch.object(automation, 'reconcile_closures', return_value={'nextCursor': ''}), \
                    patch.object(automation, 'reconcile_legacy_closures', return_value={'nextCursor': ''}), \
                    patch.object(automation.FeedbackResponse.objects, 'using') as responses, \
                    patch.object(feedback, '_feedback_response_score', return_value=score), \
                    patch.object(feedback, 'connections') as connections, \
                    patch.object(feedback, 'account_for_subject', return_value=SimpleNamespace(pk=7)), \
                    patch.object(feedback.support_tickets, 'create_staff_ticket', return_value={'id': str(quality_ticket_id(12))}) as create:
                connections.databases = {'assistant_conversations': {}}
                responses.return_value.select_related.return_value.get.return_value = item
                with transaction.atomic():
                    automation.response_saved(FeedbackResponse, item, 'default', update_fields={'status'})
                    self.assertEqual(FeedbackQualityTicket.objects.get().state, 'pending')
                    wake.assert_not_called()
                    create.assert_not_called()
                wake.assert_called_once()
                self.assertEqual(FeedbackQualityTicket.objects.get().state, expected)
                self.assertEqual(create.call_count, int(expected == 'synced'))

    def test_neutral_provider_failure_is_retried_without_a_staff_sync_action(self):
        with patch.object(runtime, 'wake_worker', side_effect=lambda: runtime._pass(('', ''))), \
                patch.object(runtime, 'automation_schema_ready', return_value=True), \
                patch.object(automation, 'reconcile_closures', return_value={'nextCursor': ''}), \
                patch.object(automation, 'reconcile_legacy_closures', return_value={'nextCursor': ''}), \
                patch.object(automation.FeedbackResponse.objects, 'using') as responses, \
                patch.object(feedback, '_feedback_response_score', return_value=60), \
                patch.object(feedback, 'connections') as connections, \
                patch.object(feedback, 'account_for_subject', return_value=SimpleNamespace(pk=7)), \
                patch.object(feedback.support_tickets, 'create_staff_ticket', side_effect=[
                    feedback.support_tickets.TicketError('Synthetic provider outage', 503),
                    {'id': str(quality_ticket_id(12))},
                ]) as create:
            connections.databases = {'assistant_conversations': {}}
            responses.return_value.select_related.return_value.get.return_value = response()
            with transaction.atomic():
                automation.response_saved(FeedbackResponse, response(), 'default', update_fields={'status'})
            self.assertEqual(FeedbackQualityTicket.objects.get().state, 'failed')
            runtime._pass(('', ''))
            self.assertEqual(create.call_count, 1)  # Backoff is respected.
            FeedbackQualityTicket.objects.filter(response_id=12).update(next_attempt_at=timezone.now())
            runtime._pass(('', ''))
        job = FeedbackQualityTicket.objects.get()
        self.assertEqual((job.state, job.attempts), ('synced', 2))
        self.assertEqual([call.kwargs['ticket']['id'] for call in create.call_args_list], [str(quality_ticket_id(12))] * 2)
