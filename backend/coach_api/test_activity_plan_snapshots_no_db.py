from datetime import datetime, timedelta, timezone
from io import StringIO
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase, RequestFactory
from django.core.management.base import CommandError

from . import activity_plan_snapshots as snapshots, activity_plan_events as events
from .services.dashboard.sections import learner_table_row


class ActivitySnapshotTests(SimpleTestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 13, 12, tzinfo=timezone.utc)
        self.plan = {'completed': 3, 'total': 12, 'percent': 25.0}
        self.payload = {'enrolmentId': 107, 'activityPlan': self.plan, 'completedRecords': 9,
                        'calculatedAt': self.now.isoformat()}
        self.row = SimpleNamespace(pk=1, scope_id='7', schema_version=snapshots.VERSION, payload=self.payload,
            expires_at=self.now+timedelta(hours=1), source_revision={})

    def test_saved_current_stale_failed_and_wrong_identity_are_distinct(self):
        fields = snapshots.snapshot_fields(self.row, 107, now=self.now)
        self.assertEqual(fields['activityPlan'], self.plan)
        self.assertEqual(fields['completedRecords'], 9)
        self.assertEqual(fields['activityPlanState'], 'ready')
        self.row.expires_at = self.now
        self.assertEqual(snapshots.snapshot_fields(self.row, 107, now=self.now)['activityPlanState'], 'updating')
        self.row.source_revision = {'error': True}
        self.assertEqual(snapshots.snapshot_fields(self.row, 107, now=self.now)['activityPlan'], self.plan)
        self.assertEqual(snapshots.snapshot_fields(self.row, 107, now=self.now)['activityPlanState'], 'unavailable')
        self.assertIsNone(snapshots.snapshot_fields(self.row, 108, now=self.now)['activityPlan'])
        self.assertIsNone(snapshots.snapshot_fields(None, 107, now=self.now)['activityPlan'])
        self.row.schema_version = 0
        self.assertIsNone(snapshots.snapshot_fields(self.row, 107, now=self.now)['activityPlan'])

    def test_empty_completed_plan_is_a_real_value(self):
        self.row.payload = {**self.payload, 'activityPlan': {'completed': 0, 'total': 0, 'percent': None}}
        self.assertEqual(snapshots.snapshot_fields(self.row, 107, now=self.now)['activityPlanState'], 'ready')

    def test_bulk_overlay_reauthorises_and_never_computes_a_plan(self):
        profiles, store = MagicMock(), MagicMock()
        profiles.annotate.return_value.filter.return_value.values_list.return_value = [(7, 107), (8, 108)]
        store.filter.return_value = [self.row]
        payload = {'learners': [{'id': '7', 'componentsCompleted': 1}, {'id': '8'}, {'id': '9'}]}
        with patch.object(snapshots.LearnerProfile.objects, 'using', return_value=profiles), \
             patch.object(snapshots, 'store', return_value=store), \
             patch.object(snapshots, 'ensure_profiles') as seed, patch.object(snapshots, 'request_refresh') as requested, \
             patch.object(snapshots, 'build_payload') as build, patch.object(snapshots.timezone, 'now', return_value=self.now):
            snapshots.attach_snapshots(' COACH@example.invalid ', payload)
        profiles.annotate.return_value.filter.assert_called_once_with(pk__in=[7, 8, 9], owner='coach@example.invalid', enrolment_id__isnull=False)
        store.filter.assert_called_once_with(scope_id__in=['7', '8'])
        seed.assert_not_called()
        requested.assert_not_called()
        build.assert_not_called()
        self.assertEqual(payload['learners'][0]['completedRecords'], 9)
        self.assertEqual(payload['learners'][0]['componentsCompleted'], 1)
        self.assertEqual(payload['learners'][1]['activityPlanState'], 'pending')
        self.assertEqual(payload['learners'][2]['activityPlanState'], 'unavailable')
        self.assertNotIn('sourceFingerprint', learner_table_row(payload['learners'][0]))
        self.assertEqual(learner_table_row(payload['learners'][0])['activityPlan'], self.plan)

    def test_projection_failure_does_not_fallback_to_expensive_read(self):
        profiles = MagicMock()
        profiles.annotate.return_value.filter.return_value.values_list.return_value = [(7, 107)]
        payload = {'learners': [{'id': '7', 'componentsCompleted': 9}]}
        with patch.object(snapshots.LearnerProfile.objects, 'using', return_value=profiles), \
             patch.object(snapshots, 'store', side_effect=RuntimeError()), \
             patch.object(snapshots, 'build_payload') as build, patch.object(snapshots.log, 'warning'):
            snapshots.attach_snapshots('coach@example.invalid', payload)
        self.assertEqual(payload['learners'][0]['activityPlanState'], 'unavailable')
        self.assertEqual(payload['learners'][0]['componentsCompleted'], 9)
        build.assert_not_called()

    def test_missing_snapshot_does_not_start_background_data_access(self):
        profiles, store = MagicMock(), MagicMock()
        profiles.annotate.return_value.filter.return_value.values_list.return_value = [(7, 107)]
        store.filter.return_value = []
        payload = {'learners': [{'id': '7'}]}
        with patch.object(snapshots.LearnerProfile.objects, 'using', return_value=profiles), \
             patch.object(snapshots, 'store', return_value=store), \
             patch.object(snapshots, 'ensure_profiles') as seed, \
             patch.object(snapshots, '_builders') as executor:
            snapshots.attach_snapshots('coach@example.invalid', payload)
        seed.assert_not_called()
        executor.submit.assert_not_called()
        self.assertEqual(payload['learners'][0]['activityPlanState'], 'pending')

    def test_busy_unrelated_learners_do_not_drop_requested_work(self):
        store = MagicMock()
        store.filter.return_value.count.return_value = 4
        store.filter.return_value.filter.return_value.order_by.return_value.first.return_value = self.row
        with patch.object(snapshots, 'store', return_value=store), \
             patch.object(snapshots.transaction, 'atomic'), patch.object(snapshots, 'connections'):
            self.assertIs(snapshots._claim([7]), self.row)
        store.filter.return_value.count.assert_not_called()
        store.filter.return_value.update.assert_called_once()

    def test_builder_rejects_changed_sources_and_retains_each_learner_type(self):
        from . import activity_plan_reconcile
        from .dashboard.application import activity_plan_counts
        for kind in ('commercial', 'apprenticeship'):
            source = SimpleNamespace(pk=107, learner_type=kind)
            with patch.object(snapshots.LearnerProfile.objects, 'using') as profiles, \
                 patch.object(snapshots.EnrolmentUser.all_learners, 'using') as sources, \
                 patch.object(activity_plan_reconcile, 'fingerprints', side_effect=[{7: 'first'}, {7: 'changed'}]), \
                 patch('learner_api.learning_plan.install_canonical_training_plan_modules', return_value=[]) as canonical, \
                 patch.object(activity_plan_counts, 'plan_activity_counts', return_value={**self.plan, 'completedRecords': 9}) as counts:
                profiles.return_value.get.return_value = SimpleNamespace(pk=7, enrolment_id=107)
                sources.return_value.get.return_value = source
                with self.assertRaises(ValueError):
                    snapshots.build_payload(7, as_of=self.now)
                canonical.assert_called_once_with(source, profiles.return_value.get.return_value)
                self.assertIs(counts.call_args.args[0], source)
                self.assertTrue(counts.call_args.kwargs['include_record_counts'])

    def test_successful_build_only_replaces_the_claimed_revision(self):
        store = MagicMock()
        store.filter.return_value.update.return_value = 1
        self.row.source_revision = {'token': 'claim'}
        with patch.object(snapshots, '_claim', return_value=self.row), \
             patch.object(snapshots, 'build_payload', return_value=self.payload), \
             patch.object(snapshots, 'store', return_value=store), \
             patch.object(snapshots.connections, 'close_all') as close:
            self.assertTrue(snapshots.refresh_one([7]))
        store.filter.assert_called_once_with(pk=1, source_revision={'token': 'claim'}, expires_at=self.row.expires_at)
        self.assertEqual(store.filter.return_value.update.call_args.kwargs['payload'], self.payload)
        close.assert_called_once()

    def test_change_while_building_keeps_dirty_marker_and_old_value(self):
        store = MagicMock()
        store.filter.return_value.update.return_value = 0
        with patch.object(snapshots, '_claim', return_value=self.row), \
             patch.object(snapshots, 'build_payload', return_value=self.payload), \
             patch.object(snapshots, 'store', return_value=store), patch.object(snapshots.connections, 'close_all'):
            self.assertFalse(snapshots.refresh_one([7]))
        self.assertEqual(store.filter.return_value.update.call_args_list[-1].kwargs, {'source_revision': {}})
        self.assertEqual(store.filter.call_args_list[0].kwargs['expires_at'], self.row.expires_at)

    def test_failure_retains_successful_payload_without_retrying(self):
        store = MagicMock()
        with patch.object(snapshots, '_claim', return_value=self.row), \
             patch.object(snapshots, 'build_payload', side_effect=RuntimeError('private detail')), \
             patch.object(snapshots, 'store', return_value=store), patch.object(snapshots.connections, 'close_all'), \
             patch.object(snapshots.log, 'warning') as log, \
             patch.object(snapshots.timezone, 'now', return_value=self.now), \
             patch.object(snapshots, 'request_refresh') as retry:
            self.assertFalse(snapshots.refresh_one([7]))
        change = store.filter.return_value.update.call_args.kwargs
        self.assertEqual(set(change), {'source_revision'})
        self.assertTrue(change['source_revision']['error'])
        self.assertEqual(change['source_revision']['failures'], 1)
        self.assertEqual(change['source_revision']['leaseUntil'], (self.now + timedelta(minutes=1)).isoformat())
        retry.assert_not_called()
        self.assertNotIn('private detail', str(log.call_args))

    def test_invalidations_wait_for_commit_and_do_not_replace_values(self):
        store = MagicMock()
        with patch.object(snapshots.transaction, 'on_commit') as commit, patch.object(snapshots, 'store', return_value=store), \
             patch.object(snapshots, 'request_refresh') as refresh:
            snapshots.mark_dirty([7], using='enrolment')
            store.filter.assert_not_called()
            refresh.assert_not_called()
            commit.call_args.args[0]()
            refresh.assert_called_once_with((7,))
        self.assertEqual(commit.call_args.kwargs, {'using': 'enrolment'})
        store.filter.assert_called_once_with(scope_id__in=['7'])
        store.filter.return_value.filter.assert_called_once_with(source_revision__error=True)
        store.filter.return_value.filter.return_value.update.assert_called_once_with(source_revision={})
        self.assertEqual(set(store.filter.return_value.update.call_args.kwargs), {'expires_at'})

    def test_refresh_requires_explicit_ids_and_empty_scope_never_queries(self):
        with patch.object(snapshots, 'store') as store:
            self.assertIsNone(snapshots._claim([]))
            with self.assertRaises(TypeError):
                snapshots.refresh_one()
        store.assert_not_called()

    def test_claim_never_discovers_unselected_due_learners(self):
        store = MagicMock()
        store.filter.return_value.count.return_value = 0
        store.filter.return_value.filter.return_value.order_by.return_value.first.return_value = None
        with patch.object(snapshots, 'store', return_value=store), \
             patch.object(snapshots.transaction, 'atomic'), patch.object(snapshots, 'connections'), \
             patch.object(snapshots.timezone, 'now', return_value=self.now):
            self.assertIsNone(snapshots._claim([7, 8]))
        self.assertIn({'expires_at__lte': self.now, 'scope_id__in': ['7', '8']},
                      [call.kwargs for call in store.filter.call_args_list])

    def test_commit_events_coalesce_and_worker_finishes_without_polling(self):
        with patch.object(snapshots, '_requests', {}), patch.object(snapshots, '_builders') as executor, \
             patch.object(snapshots.LearnerProfile.objects, 'using') as profiles, \
             patch.object(snapshots, 'ensure_profiles') as seed, \
             patch.object(snapshots, 'refresh_one', return_value=False) as refresh, \
             patch.object(snapshots.connections, 'close_all'):
            profiles.return_value.filter.return_value.exists.return_value = True
            snapshots.request_refresh([7, 7])
            snapshots.request_refresh([7])
            executor.submit.assert_called_once_with(snapshots._refresh_requested, 7)
            snapshots._refresh_requested(7)
            seed.assert_called_once_with([7])
            refresh.assert_called_once_with([7])
            self.assertEqual(snapshots._requests, {})
            self.assertEqual(executor.submit.call_count, 1)

    def test_a_new_committed_write_during_build_gets_exactly_one_more_pass(self):
        with patch.object(snapshots, '_requests', {}), patch.object(snapshots, '_builders') as executor, \
             patch.object(snapshots.LearnerProfile.objects, 'using') as profiles, \
             patch.object(snapshots, 'ensure_profiles'), \
             patch.object(snapshots, 'refresh_one', side_effect=lambda ids: snapshots.request_refresh(ids)) as refresh, \
             patch.object(snapshots.connections, 'close_all'):
            profiles.return_value.filter.return_value.exists.return_value = True
            snapshots.request_refresh([7])
            snapshots._refresh_requested(7)
            self.assertEqual(executor.submit.call_count, 2)
            refresh.side_effect = None
            snapshots._refresh_requested(7)
            self.assertEqual(executor.submit.call_count, 2)
            self.assertEqual(snapshots._requests, {})

    def test_deleted_profile_does_not_recreate_a_snapshot(self):
        with patch.object(snapshots, '_requests', {7: 'event'}), patch.object(snapshots, '_builders') as executor, \
             patch.object(snapshots.LearnerProfile.objects, 'using') as profiles, \
             patch.object(snapshots, 'ensure_profiles') as seed, patch.object(snapshots, 'refresh_one') as refresh, \
             patch.object(snapshots.connections, 'close_all'):
            profiles.return_value.filter.return_value.exists.return_value = False
            snapshots._refresh_requested(7)
            seed.assert_not_called()
            refresh.assert_not_called()
            executor.submit.assert_not_called()



class ActivityEventTests(SimpleTestCase):
    def test_source_resolution_waits_for_commit_and_is_scoped(self):
        with patch.object(snapshots.transaction, 'on_commit') as commit, \
             patch.object(snapshots.LearnerProfile.objects, 'using') as profiles, \
             patch.object(snapshots, 'mark_dirty') as dirty:
            snapshots.mark_sources_dirty([107, 107], using='enrolment')
            profiles.assert_not_called()
            dirty.assert_not_called()
            profiles.return_value.filter.return_value.values_list.return_value = [7]
            commit.call_args.args[0]()
            profiles.return_value.filter.assert_called_once_with(enrolment_id__in=(107,))
            dirty.assert_called_once_with([7], using='enrolment')

    def test_explicit_write_scope_never_invalidates_other_learners(self):
        request = RequestFactory().post('/curriculum_api/components/')
        request.curriculum_changed = True
        request.activity_plan_profile_ids = [7, 8]
        with patch.object(snapshots, 'mark_dirty') as dirty:
            events.ActivityPlanInvalidationMiddleware(lambda r: SimpleNamespace(status_code=200))(request)
        dirty.assert_not_called()  # Database triggers now own all mutations.

    def test_progress_profile_and_source_changes_have_correct_identity(self):
        # No parallel signal path may rebuild a plan before its DB notification.
        for name in ('progress_changed', 'profile_changed', 'source_changed'):
            self.assertFalse(hasattr(events, name))

    def test_raw_writes_are_invalidated_only_after_success(self):
        factory = RequestFactory()
        with patch.object(snapshots, 'mark_dirty') as dirty, patch.object(snapshots, 'mark_sources_dirty') as source:
            for method, status in [('get', 200), ('post', 400), ('post', 403), ('post', 500)]:
                events.ActivityPlanInvalidationMiddleware(lambda r: SimpleNamespace(status_code=status))(
                    getattr(factory, method)('/curriculum_api/components'))
            dirty.assert_not_called()
            middleware = events.ActivityPlanInvalidationMiddleware(lambda r: SimpleNamespace(status_code=200))
            for path in ('/curriculum_api/performance/record/', '/curriculum_api/activity/record/',
                         '/curriculum_api/curriculum/modules/example/changes/', '/audit_api/read/'):
                middleware(factory.post(path))
            dirty.assert_not_called()
            request = factory.post('/curriculum_api/curriculum/modules/example/structure/')
            request.curriculum_changed = True
            middleware(request)
            middleware(factory.post('/learner_api/progress/apprenticeship/107/'))
            middleware(factory.patch('/learner_api/learning-plan/108/'))
        dirty.assert_not_called()
        source.assert_not_called()


class ActivityRefreshCommandTests(SimpleTestCase):
    def test_invalid_or_unbounded_requests_fail_before_reading(self):
        from .management.commands import refresh_activity_plan_snapshots as command
        for ids in ([], [0], [2**63], list(range(1, 102))):
            with self.subTest(ids=len(ids)), patch.object(command.LearnerProfile.objects, 'using') as profiles:
                with self.assertRaises(CommandError):
                    command.Command().handle(learner_ids=ids)
                profiles.assert_not_called()

    def test_command_processes_only_selected_ids_once_and_reports_busy_or_failed_work(self):
        from .management.commands import refresh_activity_plan_snapshots as command
        for success in (True, False):
            with self.subTest(success=success), \
                 patch.object(command.LearnerProfile.objects, 'using') as profiles, \
                 patch.object(command, 'ensure_profiles') as seed, \
                 patch.object(command, 'store') as store, \
                 patch.object(command, 'ThreadPoolExecutor') as executor, \
                 patch.object(command.connections, 'close_all'):
                profiles.return_value.filter.return_value.values_list.return_value = [7, 8]
                pool = executor.return_value.__enter__.return_value
                pool.submit.return_value.result.return_value = success
                instance = command.Command(stdout=StringIO())
                if success:
                    instance.handle(learner_ids=[7, 8, 7])
                else:
                    with self.assertRaises(CommandError):
                        instance.handle(learner_ids=[7, 8, 7])
                profiles.return_value.filter.assert_called_once_with(pk__in=[7, 8], enrolment_id__isnull=False)
                seed.assert_called_once_with([7, 8])
                store.return_value.filter.assert_called_once_with(scope_id__in=['7', '8'])
                self.assertEqual([call.args for call in pool.submit.call_args_list],
                                 [(command.refresh_one, [7]), (command.refresh_one, [8])])

    def test_missing_selected_profile_blocks_all_writes(self):
        from .management.commands import refresh_activity_plan_snapshots as command
        with patch.object(command.LearnerProfile.objects, 'using') as profiles, \
             patch.object(command, 'ensure_profiles') as seed, patch.object(command, 'store') as store, \
             patch.object(command.connections, 'close_all'):
            profiles.return_value.filter.return_value.values_list.return_value = [7]
            with self.assertRaises(CommandError):
                command.Command().handle(learner_ids=[7, 8])
            seed.assert_not_called()
            store.assert_not_called()
