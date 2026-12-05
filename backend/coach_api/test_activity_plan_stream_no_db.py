import asyncio
from contextlib import ExitStack
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from django.test import SimpleTestCase, RequestFactory, AsyncRequestFactory
from django.utils import timezone
from . import activity_plan_stream as endpoint


class ActivityPlanStreamTests(SimpleTestCase):
    def request(self, role='coach', params=None, authenticated=True):
        request = AsyncRequestFactory().get('/coach_api/coach/dashboard/activity-plan-events',
            {'learnerIds': '7', **(params or {})})
        account = SimpleNamespace(subject_type='staff', subject_id=1, role='staff')
        request.login_account = account
        with ExitStack() as stack:
            stack.enter_context(patch('login.permissions.authenticate_request', return_value=account if authenticated else None))
            stack.enter_context(patch('login.permissions._accesses_of', return_value=frozenset({role})))
            stack.enter_context(patch('coach_api.auth._find_canonical_coach',
                side_effect=lambda email: SimpleNamespace(pk='canonical-' + email, email=email)))
            stack.enter_context(patch('coach_api.auth._staff_access', side_effect=lambda user: user.access))
            users = stack.enter_context(patch('coach_api.auth.StaffUser.objects'))
            users.filter.return_value.only.return_value.first.return_value = SimpleNamespace(id=1, email='coach-a@example.invalid', access=role)
            stack.enter_context(patch('coach_api.auth._find_coach_staff', return_value=SimpleNamespace(
                id=2, email='coach-b@example.invalid', access='coach')))
            return endpoint.activity_plan_stream(request)

    def test_coach_and_explicit_admin_view_as_retain_server_owner_filter(self):
        for role, params, email in [('coach', {}, 'coach-a@example.invalid'),
                                   ('super-admin', {'viewAsCoach': 'coach-b@example.invalid'}, 'coach-b@example.invalid')]:
            with patch.object(endpoint.LearnerProfile.objects, 'using') as profiles, \
                 patch.object(endpoint, 'connection_parameters', return_value=({}, ('safe', None))):
                query = profiles.return_value.annotate.return_value.filter
                query.return_value.values_list.return_value = [(7, 107)]
                response = self.request(role=role, params=params)
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.is_async)
                self.assertEqual(response['X-Accel-Buffering'], 'no')
                from django.middleware.gzip import GZipMiddleware
                gzip_request = RequestFactory().get('/', HTTP_ACCEPT_ENCODING='gzip')
                GZipMiddleware(lambda r: response).process_response(gzip_request, response)
                self.assertEqual(response['Content-Encoding'], 'identity')
                query.assert_called_once_with(pk__in=[7], owner=email, enrolment_id__isnull=False)
                response.close()

    def test_wrong_roles_and_forged_coach_are_denied_before_stream_connection(self):
        for kwargs, status in [({'authenticated': False}, 401), ({'role': 'tutor'}, 403),
                ({'role': 'super-admin'}, 403), ({'params': {'viewAsCoach': 'coach-b@example.invalid'}}, 403)]:
            with patch.object(endpoint, 'connection_parameters') as connect:
                self.assertEqual(self.request(**kwargs).status_code, status)
                connect.assert_not_called()

    def test_foreign_learner_never_opens_a_subscription(self):
        with patch.object(endpoint.LearnerProfile.objects, 'using') as profiles, \
             patch.object(endpoint, 'connection_parameters') as connect:
            profiles.return_value.annotate.return_value.filter.return_value.values_list.return_value = []
            self.assertEqual(self.request().status_code, 404)
            connect.assert_not_called()

    def test_ids_are_bounded_and_events_cannot_expand_subscription(self):
        self.assertEqual(endpoint.selected_ids('7,8,7'), [7, 8])
        for value in ('', '0', '-1', '1 OR true', str(2**63), ','.join(map(str, range(1, 27)))):
            with self.assertRaises(ValueError):
                endpoint.selected_ids(value)
        self.assertEqual(endpoint.notification('{"kind":"source","ids":[7,999]}', [7, 8]), ('source', {7}))
        for value in ('[]', '{"kind":"source","ids":[true]}', '{"kind":"all","ids":[7]}'):
            with self.assertRaises(ValueError):
                endpoint.notification(value, [7])

    def test_read_reauthorizes_and_only_queues_dirty_owned_ids(self):
        request = RequestFactory().get('/')
        request.login_account = 'stale session'
        now = timezone.now()
        row = SimpleNamespace(scope_id='7', schema_version=endpoint.snapshots.VERSION,
            payload={'enrolmentId': 107, 'activityPlan': {'completed': 1, 'total': 2, 'percent': 50}},
            source_revision={}, expires_at=now+timedelta(days=1))
        store = MagicMock()
        store.filter.return_value = MagicMock()
        store.filter.return_value.__iter__.return_value = iter([row])
        def ownership(req, ids):
            self.assertFalse(hasattr(req, 'login_account'))
            return {7: 107, 8: 108}
        with patch.object(endpoint, 'owned_ids', side_effect=ownership), \
             patch.object(endpoint.snapshots, 'store', return_value=store), \
             patch.object(endpoint.snapshots, 'ensure_profiles') as seed, \
             patch.object(endpoint.snapshots, 'request_refresh') as refresh, \
             patch.object(endpoint.connections, 'close_all'):
            results = endpoint.read_selected(request, [7, 8, 9], prepare=True)
        seed.assert_called_once_with([8])
        refresh.assert_called_once_with([8])
        self.assertEqual(results[0]['activityPlanState'], 'ready')
        self.assertEqual(results[2], {'learnerId': '9', 'removed': True})

    def test_snapshot_delivery_never_requests_another_calculation(self):
        with patch.object(endpoint, 'owned_ids', return_value={7: 107}), \
             patch.object(endpoint.snapshots, 'store') as store, \
             patch.object(endpoint.snapshots, 'request_refresh') as refresh, \
             patch.object(endpoint.connections, 'close_all'):
            store.return_value.filter.return_value = []
            endpoint.read_selected(RequestFactory().get('/'), [7], prepare=False)
            refresh.assert_not_called()

    def test_second_viewer_does_not_change_inflight_dirty_revision(self):
        row = SimpleNamespace(scope_id='7', schema_version=endpoint.snapshots.VERSION,
            payload={'enrolmentId': 107}, source_revision={'token': 'another-worker'},
            expires_at=timezone.now()-timedelta(seconds=1))
        store = MagicMock()
        store.filter.return_value.__iter__.return_value = iter([row])
        with patch.object(endpoint, 'owned_ids', return_value={7: 107}), \
             patch.object(endpoint.snapshots, 'store', return_value=store), \
             patch.object(endpoint.snapshots, 'ensure_profiles'), \
             patch.object(endpoint.snapshots, 'request_refresh'), patch.object(endpoint.connections, 'close_all'):
            endpoint.read_selected(RequestFactory().get('/'), [7], prepare=True)
        store.filter.assert_called_once_with(scope_id__in=['7'])
        store.filter.return_value.update.assert_not_called()

    def test_revoked_session_cannot_read_or_prepare_plans(self):
        with patch.object(endpoint, 'owned_ids', return_value=SimpleNamespace(status_code=401)), \
             patch.object(endpoint.snapshots, 'store') as store, patch.object(endpoint.connections, 'close_all'):
            with self.assertRaises(PermissionError):
                endpoint.read_selected(RequestFactory().get('/'), [7], prepare=True)
            store.assert_not_called()

    def test_stream_listens_before_initial_read_and_only_consumes_affected_ids(self):
        async def scenario():
            queue = asyncio.Queue()
            conn = MagicMock()
            conn.__aenter__ = AsyncMock(return_value=conn)
            conn.__aexit__ = AsyncMock(return_value=False)
            conn.execute = AsyncMock(return_value=SimpleNamespace(fetchone=AsyncMock(return_value=('safe', None))))
            async def notifications():
                while True:
                    yield await queue.get()
            conn.notifies = notifications
            reads = []
            def read(request, ids, *, prepare):
                self.assertIn(f'LISTEN {endpoint.CHANNEL}', [c.args[0] for c in conn.execute.call_args_list])
                reads.append((ids, prepare))
                return []
            with patch.object(endpoint.psycopg.AsyncConnection, 'connect', new=AsyncMock(return_value=conn)), \
                 patch.object(endpoint, 'read_selected', side_effect=read):
                stream = endpoint.stream(SimpleNamespace(), [7, 8], {}, ('safe', None))
                self.assertIn('event: plans', await anext(stream))
                await queue.put(SimpleNamespace(payload='{"kind":"source","ids":[999]}'))
                await queue.put(SimpleNamespace(payload='{"kind":"source","ids":[7]}'))
                await asyncio.wait_for(anext(stream), 2)
                self.assertEqual(reads, [([7, 8], True), ([7], True)])
                await queue.put(SimpleNamespace(payload='{"kind":"snapshot","ids":[7]}'))
                await asyncio.wait_for(anext(stream), 2)
                self.assertEqual(reads[-1], ([7], False))
                async def idle_timeout(awaitable, **kwargs):
                    awaitable.close()
                    raise asyncio.TimeoutError
                with patch.object(endpoint.asyncio, 'wait_for', side_effect=idle_timeout):
                    self.assertEqual(await anext(stream), ': keepalive\n\n')
                self.assertEqual(len(reads), 3)  # Idle transport never re-reads data.
                await stream.aclose()
                conn.__aexit__.assert_awaited_once()
        asyncio.run(scenario())

    def test_notification_connection_drops_sync_cursor_and_verifies_branch(self):
        db = MagicMock(vendor='postgresql')
        db.get_connection_params.return_value = {'host': 'example-pooler.eu.neon.tech', 'cursor_factory': object()}
        db.cursor.return_value.__enter__.return_value.fetchone.return_value = ('safe', 'branch', True)
        with patch.object(endpoint, 'connections', {'enrolment': db}):
            params, identity = endpoint.connection_parameters()
        self.assertNotIn('cursor_factory', params)
        self.assertEqual(params['host'], 'example.eu.neon.tech')
        self.assertTrue(params['autocommit'])
        self.assertEqual(identity, ('safe', 'branch'))

    def test_stream_is_protected_by_existing_coach_auth(self):
        request = RequestFactory().get('/coach_api/coach/dashboard/activity-plan-events?learnerIds=7')
        with patch('login.permissions.authenticate_request', return_value=None), \
             patch.object(endpoint, 'connection_parameters') as connection:
            self.assertEqual(endpoint.activity_plan_stream(request).status_code, 401)
            connection.assert_not_called()

    def test_non_asgi_server_fails_explicitly_instead_of_buffering_infinite_stream(self):
        raw = endpoint.activity_plan_stream.__wrapped__.__wrapped__.__wrapped__
        request = RequestFactory().get('/?learnerIds=7')
        with patch.object(endpoint, 'connection_parameters') as connection:
            self.assertEqual(raw(request).status_code, 503)
            connection.assert_not_called()
