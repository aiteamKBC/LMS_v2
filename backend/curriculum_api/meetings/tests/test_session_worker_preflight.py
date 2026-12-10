"""Real preflight with mocked credentials: no AWS calls or queue writes."""
from io import StringIO
from contextlib import nullcontext
from unittest.mock import Mock,patch
from django.core.management.base import CommandError
from django.http import JsonResponse
from django.test import SimpleTestCase,override_settings
from ...meetings.infrastructure.session_worker_preflight import archive_runtime_preflight


@override_settings(STORAGE_BACKEND='s3',AWS_S3_STORAGE_BUCKET='synthetic-bucket',AZURE_STORAGE_ACCOUNT='synthetic',AZURE_STORAGE_KEY='')
class WorkerArchivePreflightTests(SimpleTestCase):
    def test_iam_credentials_are_resolved_before_the_worker_is_allowed(self):
        with patch('boto3.Session')as session:
            credentials=session.return_value.get_credentials.return_value
            origin=archive_runtime_preflight()
        credentials.get_frozen_credentials.assert_called_once_with()
        self.assertTrue(origin.endswith(':s3'))

    def test_missing_role_credentials_fail_without_revealing_settings(self):
        with patch('boto3.Session')as session,self.assertLogs('curriculum_api.meetings.infrastructure.session_worker_preflight',level='WARNING')as logs:
            session.return_value.get_credentials.return_value=None
            with self.assertRaisesMessage(CommandError,'NoCredentialsError'):
                archive_runtime_preflight()
        self.assertIn('no session jobs claimed',' '.join(logs.output))
        self.assertNotIn('synthetic-bucket',' '.join(logs.output))

    def test_provider_exception_text_is_never_logged_or_returned(self):
        with patch('boto3.Session',side_effect=RuntimeError('private-token@example.invalid')), self.assertLogs('curriculum_api.meetings.infrastructure.session_worker_preflight',level='WARNING')as logs:
            with self.assertRaises(CommandError)as error:archive_runtime_preflight()
        self.assertNotIn('private-token',str(error.exception)+' '.join(logs.output))

    def test_refused_preflight_prevents_discovery_claims_and_provider_calls(self):
        from ...management.commands import process_session_results as worker
        with patch.object(worker,'archive_runtime_preflight',side_effect=CommandError('Refused')), \
             patch.object(worker,'connections')as connections, patch.object(worker,'archive_series')as archive:
            with self.assertRaisesMessage(CommandError,'Refused'):
                worker.Command(stdout=StringIO()).handle(limit=1,scheduled=True,provision_container=False)
        connections.__getitem__.assert_not_called()
        archive.assert_not_called()

    @override_settings(AWS_S3_STORAGE_BUCKET='')
    def test_missing_namespace_configuration_is_rejected_before_loading_credentials(self):
        with patch('boto3.Session')as session,self.assertLogs('curriculum_api.meetings.infrastructure.session_worker_preflight',level='WARNING'):
            with self.assertRaisesMessage(CommandError,'ValueError'):archive_runtime_preflight()
        session.assert_not_called()


class WorkerRecordingWaitTests(SimpleTestCase):
    """Run the real command flow; queue SQL and all providers are test doubles."""

    def run_batch(self, archive, *, graph_errors=(), attachment_errors=()):
        from ...management.commands import process_session_results as worker
        cursor = Mock()
        connection = Mock()
        connection.cursor.return_value.__enter__ = Mock(return_value=cursor)
        connection.cursor.return_value.__exit__ = Mock(return_value=False)
        cursor.fetchone.return_value = ('SERIES', False)
        output = StringIO()
        error = None
        with patch.object(worker, 'archive_runtime_preflight', return_value='synthetic:instance:1:s3'), \
             patch.object(worker, 'connections', {'default': connection}), \
             patch.object(worker.transaction, 'atomic', side_effect=nullcontext), \
             patch.object(worker, 'archive_series', return_value=archive), \
             patch.object(worker, 'reconcile_component_links'), \
             patch.object(worker, 'sync_post_lecture_feedback') as feedback, \
             patch('curriculum_api.views.curriculum_teams_meeting_artifacts',
                   return_value=JsonResponse({'errors': list(graph_errors)})), \
             patch('curriculum_api.meetings.infrastructure.session_attachment_import.sync_series_attachments',
                   return_value=list(attachment_errors)), \
             patch('curriculum_api.session_captions.sync_pending_captions'):
            try:
                worker.Command(stdout=output).handle(limit=1, scheduled=False,
                    provision_container=False, live_session_ids=['SERIES'])
            except CommandError as failure:
                error = failure
        updates = [call.args for call in cursor.execute.call_args_list
                   if 'SET state=CASE' in call.args[0]]
        self.assertEqual(len(updates), 1)
        return updates[0], feedback, output.getvalue(), error

    def test_waiting_video_is_queued_without_a_failure_or_completion_side_effect(self):
        from ...session_archive import ArchiveResult
        (sql, params), feedback, output, error = self.run_batch(
            ArchiveResult(pending_recordings=['RECORDING']))
        self.assertIsNone(error)
        self.assertEqual(params[:4], ['queued', '', True, True])
        feedback.assert_not_called()
        self.assertIn('1 sessions are waiting for recording processing.', output)

    def test_real_graph_error_stays_failed_while_a_video_is_waiting(self):
        from ...session_archive import ArchiveResult
        (sql, params), feedback, output, error = self.run_batch(
            ArchiveResult(pending_recordings=['RECORDING']),
            graph_errors=['recording: HTTP 404 private provider detail'])
        self.assertIsInstance(error, CommandError)
        self.assertEqual(params[:4], ['failed', 'Recording sync failed (HTTP 404)', False, False])
        self.assertNotIn('private provider detail', params[1])
        feedback.assert_not_called()

    def test_real_archive_failure_stays_failed_even_with_pending_work(self):
        from ...session_archive import ArchiveResult
        (sql, params), feedback, output, error = self.run_batch(
            ArchiveResult(['The prepared video needs review.'], pending_recordings=['OTHER']))
        self.assertIsInstance(error, CommandError)
        self.assertEqual(params[:4], ['failed', 'The prepared video needs review.', False, False])
        feedback.assert_not_called()

    def test_attachment_failure_is_not_hidden_by_a_waiting_recording(self):
        from ...session_archive import ArchiveResult
        (sql, params), feedback, output, error = self.run_batch(
            ArchiveResult(pending_recordings=['RECORDING']), attachment_errors=['Attachment import failed.'])
        self.assertIsInstance(error, CommandError)
        self.assertEqual(params[0], 'failed')
        self.assertIn('Attachment import failed.', params[1])
        feedback.assert_not_called()

    def test_completed_archive_keeps_existing_completion_and_feedback(self):
        from ...session_archive import ArchiveResult
        (sql, params), feedback, output, error = self.run_batch(ArchiveResult())
        self.assertIsNone(error)
        self.assertEqual(params[:4], ['complete', '', False, False])
        feedback.assert_called_once_with('SERIES')

    def test_existing_plain_error_list_remains_supported(self):
        (sql, params), feedback, output, error = self.run_batch([])
        self.assertIsNone(error)
        self.assertEqual(params[0], 'complete')
        feedback.assert_called_once_with('SERIES')
