"""Scoped authoring dispatch: no historical queue discovery or live media IO."""
import json
import io
import threading
from contextlib import nullcontext
from datetime import timedelta
from unittest.mock import Mock, call, patch
from uuid import uuid4

from django.db import transaction
from django.test import RequestFactory, SimpleTestCase, TestCase
from django.utils import timezone

from curriculum_api import video_imports as imports
from curriculum_api.catalogue.infrastructure import authoring_video_dispatch as dispatch
from curriculum_api.catalogue.infrastructure import free_course_video_jobs as free_jobs
from curriculum_api.models import CurriculumVideoImport


class AuthoringVideoDispatchTests(TestCase):
    def asset(self, **overrides):
        ident = str(uuid4())
        return CurriculumVideoImport.objects.create(**{
            'target_kind': 'free_course', 'target_id': 'COURSE', 'component_id': ident,
            'fingerprint': ident, 'title': 'Synthetic lesson',
            'source_url': 'https://example.test/video.mp4', **overrides,
        })

    def test_selected_video_bypasses_old_recordings_and_unselected_authoring(self):
        for _ in range(25):
            self.asset(target_kind='live_collection')
        self.asset(target_kind='module')
        self.asset(target_kind='template')
        selected = self.asset()
        with patch.object(imports, 'process') as process, \
                patch.object(imports, 'run_pending', side_effect=AssertionError('Global queue read')), \
                patch('curriculum_api.catalogue.infrastructure.video_changes.capture_pending',
                      side_effect=AssertionError('Global event read')), self.assertNumQueries(1):
            self.assertEqual(dispatch.process_selected((selected.pk, selected.pk)), 1)
        process.assert_called_once_with(str(selected.pk))
        self.assertEqual(CurriculumVideoImport.objects.filter(target_kind='live_collection', status='queued').count(), 25)

    def test_only_pending_authoring_with_available_leases_is_processed(self):
        excluded = [self.asset(target_kind=kind) for kind in ('live_session', 'live_collection', 'coach_recording')]
        excluded += [self.asset(status=status) for status in ('ready', 'failed', 'superseded')]
        excluded.append(self.asset(lease_until=timezone.now() + timedelta(minutes=10)))
        queued = self.asset(target_kind='module')
        expired = self.asset(target_kind='template', status='processing', lease_until=timezone.now() - timedelta(minutes=1))
        with patch.object(imports, 'process') as process:
            self.assertEqual(dispatch.process_selected([row.pk for row in excluded + [queued, expired]]), 2)
        self.assertEqual(process.call_args_list, [call(str(queued.pk)), call(str(expired.pk))])

    def test_unclaimed_failure_is_visible_and_does_not_block_next_video(self):
        failed, next_video, untouched = self.asset(), self.asset(), self.asset()
        with patch.object(imports, 'process', side_effect=[RuntimeError('private credential'), None]) as process, \
                self.assertLogs(dispatch.logger, level='ERROR') as logs:
            dispatch.process_selected((failed.pk, next_video.pk))
        self.assertEqual(process.call_count, 2)
        failed.refresh_from_db()
        untouched.refresh_from_db()
        self.assertEqual(failed.status, 'failed')
        self.assertIn('Save this video again', failed.error)
        self.assertNotIn('private credential', failed.error + str(logs.output))
        self.assertEqual(untouched.status, 'queued')

    def test_error_recording_does_not_overwrite_active_or_completed_work(self):
        active = self.asset(lease_until=timezone.now() + timedelta(minutes=10))
        ready = self.asset(status='ready')
        with self.assertLogs(dispatch.logger, level='ERROR'):
            dispatch._record_failure((active.pk, ready.pk), RuntimeError())
        active.refresh_from_db()
        ready.refresh_from_db()
        self.assertEqual((active.status, active.error, ready.status, ready.error), ('queued', '', 'ready', ''))

    def test_status_refresh_dispatches_only_its_pending_video_after_commit(self):
        selected = self.asset(component_id='VIDEO')
        self.asset(target_id='OTHER-COURSE', component_id='VIDEO')
        request = RequestFactory().get('/video/')
        with patch.object(imports, 'enabled', return_value=True), \
                patch.object(imports, 'target', return_value=('components', [{'id': 'VIDEO'}], {})), \
                patch.object(imports, 'wake_authoring_worker') as wake, patch.object(imports, 'wake_worker') as global_wake:
            with self.captureOnCommitCallbacks(execute=True):
                response = imports._component_video(request, 'free_course', 'COURSE', 'VIDEO')
                wake.assert_not_called()
            wake.assert_called_once_with((selected.pk,))
            global_wake.assert_not_called()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content)['import']['id'], str(selected.pk))

    def test_ready_or_unsaved_status_read_starts_no_worker(self):
        self.asset(component_id='VIDEO', status='ready')
        with patch.object(imports, 'enabled', return_value=True), \
                patch.object(imports, 'target', return_value=('components', [{'id': 'VIDEO'}], {})), \
                patch.object(imports, 'wake_authoring_worker') as wake, patch.object(imports, 'wake_worker') as global_wake:
            with self.captureOnCommitCallbacks(execute=True):
                for component_id in ('VIDEO', 'UNSAVED'):
                    imports._component_video(RequestFactory().get('/video/'), 'free_course', 'COURSE', component_id)
            wake.assert_not_called()
            global_wake.assert_not_called()

    def free_course_save(self):
        rows = [{'id': ident, 'type': 'video', 'title': 'Synthetic lesson',
                 'settings_json': {'videoUrl': 'https://example.test/video.mp4'}} for ident in ('SELECTED', 'SIBLING')]
        with patch.object(imports, 'enabled', return_value=True), \
                patch.object(free_jobs, 'target', return_value=('components', rows, {})):
            free_jobs.queue_saved_videos('COURSE', rows,
                {'clientIdMap': {'components': {'client:video': 'SELECTED'}}}, ['client:video'])

    def test_free_course_dispatches_only_requested_mapped_component_after_commit(self):
        with patch.object(imports, 'wake_authoring_worker') as wake, patch.object(imports, 'wake_worker') as global_wake:
            with self.captureOnCommitCallbacks(execute=True):
                self.free_course_save()
                wake.assert_not_called()
            asset = CurriculumVideoImport.objects.get()
            self.assertEqual((asset.target_kind, asset.component_id), ('free_course', 'SELECTED'))
            wake.assert_called_once_with((asset.pk,))
            global_wake.assert_not_called()

    def test_rolled_back_free_course_save_never_starts_worker(self):
        with patch.object(imports, 'wake_authoring_worker') as wake, self.captureOnCommitCallbacks(execute=True):
            with self.assertRaisesRegex(RuntimeError, 'Rollback'), transaction.atomic():
                self.free_course_save()
                raise RuntimeError('Rollback')
        wake.assert_not_called()
        self.assertFalse(CurriculumVideoImport.objects.exists())

    def test_committed_free_course_save_reaches_provider_once_and_keeps_source(self):
        source = 'https://example.test/video.mp4'
        component = {'id': 'VIDEO', 'type': 'video', 'title': 'Synthetic lesson',
                     'settings_json': {'videoUrl': source, 'lessonContent': 'Keep this'}}
        scope = {'free_course_module_id': 'COURSE', 'free_course_name': 'Synthetic course',
                 'collection_name': 'Free course'}
        provider = Mock()
        provider.free_course_collection.return_value = 'collection'
        provider.find_import.return_value = None
        provider.create.return_value = {'guid': 'c1c2c3c4-1234-5678-abcd-123456789abc'}
        provider.video.return_value = {'status': 4}
        for name, value in (('_lock', threading.Lock()), ('_pending', {}), ('_scheduled', set()), ('_running', False)):
            self.enterContext(patch.object(dispatch, name, value))
        self.enterContext(patch.object(dispatch, 'close_old_connections'))
        thread = self.enterContext(patch.object(dispatch.threading, 'Thread'))
        self.enterContext(patch.object(imports, 'enabled', return_value=True))
        self.enterContext(patch.object(imports, 'BunnyStream', return_value=provider))
        self.enterContext(patch.object(imports, 'download_video', side_effect=lambda _:
            nullcontext(io.BytesIO(b'\x00\x00\x00\x20ftypisom' + b'\x00' * 64))))
        self.enterContext(patch.object(free_jobs, 'target', return_value=('components', [component], scope)))
        for attempt in range(2):
            with self.captureOnCommitCallbacks(execute=True):
                free_jobs.queue_saved_videos('COURSE', [component], {}, ['VIDEO'])
                if attempt == 0:
                    provider.upload.assert_not_called()
            # Execute the real dispatcher/processor on the test connection.
            thread.call_args.kwargs['target']()
        asset = CurriculumVideoImport.objects.get()
        self.assertEqual((asset.status, asset.source_url), ('ready', source))
        self.assertEqual(component['settings_json'], {'videoUrl': source, 'lessonContent': 'Keep this'})
        provider.create.assert_called_once()
        provider.upload.assert_called_once()


class AuthoringVideoDispatchQueueTests(SimpleTestCase):
    def setUp(self):
        for name, value in (('_lock', threading.Lock()), ('_pending', {}), ('_scheduled', set()), ('_running', False)):
            self.enterContext(patch.object(dispatch, name, value))
        self.enterContext(patch.object(dispatch, 'close_old_connections'))
        self.enabled = self.enterContext(patch.object(imports, 'enabled', return_value=True))
        self.thread = self.enterContext(patch.object(dispatch.threading, 'Thread'))

    def drain(self):
        self.thread.call_args.kwargs['target']()

    def test_new_save_while_busy_is_retained_without_duplicate_in_flight_work(self):
        first, second = str(uuid4()), str(uuid4())
        def process(ids):
            if ids == (first,):
                dispatch.wake_authoring_worker((first, second, second))
        with patch.object(dispatch, 'process_selected', side_effect=process) as selected:
            dispatch.wake_authoring_worker((first, first))
            self.drain()
        self.assertEqual(selected.call_args_list, [call((first,)), call((second,))])
        self.thread.assert_called_once()
        self.assertFalse(dispatch._running)
        self.assertFalse(dispatch._pending)
        self.assertFalse(dispatch._scheduled)

    def test_empty_request_never_checks_database_or_starts_worker(self):
        dispatch.wake_authoring_worker(())
        self.enabled.assert_not_called()
        self.thread.assert_not_called()

    def test_disabled_imports_never_start_worker(self):
        self.enabled.return_value = False
        dispatch.wake_authoring_worker((uuid4(),))
        self.thread.assert_not_called()

    def test_failed_thread_start_retains_ids_for_next_explicit_request(self):
        ident = str(uuid4())
        self.thread.return_value.start.side_effect = RuntimeError('private credential')
        with self.assertLogs(dispatch.logger, level='ERROR') as logs:
            dispatch.wake_authoring_worker((ident,))
        self.assertNotIn('private credential', str(logs.output))
        self.assertFalse(dispatch._running)
        self.assertIn(ident, dispatch._pending)
        self.thread.return_value.start.side_effect = None
        with patch.object(dispatch, 'process_selected') as selected:
            dispatch.wake_authoring_worker((ident,))
            self.drain()
        selected.assert_called_once_with((ident,))
