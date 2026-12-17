"""C8: learner-analytics is built once at a time, cached, and in batches.

No database: the roster, the sidecar queries and the serialiser are faked.
"""

import threading
import time
from types import SimpleNamespace
from unittest import mock

from django.core.cache import cache
from django.test import RequestFactory, SimpleTestCase as TestCase, override_settings

from engagement_api import analytics_cache, views

LOCMEM = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'c8-tests'}}


@override_settings(CACHES=LOCMEM, LEARNER_ANALYTICS_WAIT_SECONDS=2)
class CachedBuildTests(TestCase):
    key = 'engagement:learner-analytics::'

    def setUp(self):
        cache.clear()

    def test_fresh_result_is_returned_without_building(self):
        cache.set(self.key, ['cached'])
        build = mock.Mock()
        self.assertEqual(analytics_cache.cached_build(self.key, build), ['cached'])
        build.assert_not_called()

    def test_miss_builds_once_and_keeps_fresh_and_last_good_copies(self):
        build = mock.Mock(return_value=[{'id': '1'}])
        self.assertEqual(analytics_cache.cached_build(self.key, build), [{'id': '1'}])
        self.assertEqual(cache.get(self.key), [{'id': '1'}])
        self.assertEqual(cache.get(analytics_cache.stale_key(self.key)), [{'id': '1'}])
        self.assertIsNone(cache.get(analytics_cache.lock_key(self.key)))  # released
        build.assert_called_once()

    def test_empty_roster_is_cached_too(self):
        build = mock.Mock(return_value=[])
        self.assertEqual(analytics_cache.cached_build(self.key, build), [])
        self.assertEqual(analytics_cache.cached_build(self.key, build), [])
        build.assert_called_once()

    def test_while_another_worker_builds_the_last_good_result_is_served(self):
        cache.set(analytics_cache.lock_key(self.key), 'other-worker', 60)
        cache.set(analytics_cache.stale_key(self.key), ['yesterday'])
        build = mock.Mock()
        self.assertEqual(analytics_cache.cached_build(self.key, build), ['yesterday'])
        build.assert_not_called()

    def test_without_a_last_good_result_waits_for_the_other_build(self):
        cache.set(analytics_cache.lock_key(self.key), 'other-worker', 60)

        def other_worker_finishes(_seconds):
            cache.set(self.key, ['built elsewhere'])

        build = mock.Mock()
        result = analytics_cache.cached_build(self.key, build, sleep=other_worker_finishes)
        self.assertEqual(result, ['built elsewhere'])
        build.assert_not_called()

    def test_gives_up_with_preparing_when_nothing_arrives(self):
        cache.set(analytics_cache.lock_key(self.key), 'other-worker', 60)
        now = [0.0]

        def fake_sleep(seconds):
            now[0] += seconds

        with self.assertRaises(analytics_cache.AnalyticsPreparing):
            analytics_cache.cached_build(self.key, mock.Mock(), sleep=fake_sleep, clock=lambda: now[0])

    def test_takes_over_when_the_other_builders_lock_expires(self):
        cache.set(analytics_cache.lock_key(self.key), 'dead-worker', 60)

        def lock_expires(_seconds):
            cache.delete(analytics_cache.lock_key(self.key))

        build = mock.Mock(return_value=['rebuilt'])
        self.assertEqual(analytics_cache.cached_build(self.key, build, sleep=lock_expires), ['rebuilt'])
        build.assert_called_once()

    def test_lock_is_released_when_the_build_fails(self):
        with self.assertRaises(RuntimeError):
            analytics_cache.cached_build(self.key, mock.Mock(side_effect=RuntimeError('db down')))
        self.assertIsNone(cache.get(analytics_cache.lock_key(self.key)))

    def test_a_lock_taken_over_by_someone_else_is_not_released(self):
        def build():
            cache.set(analytics_cache.lock_key(self.key), 'someone-else', 60)  # our lock expired and was retaken
            return ['x']

        analytics_cache.cached_build(self.key, build)
        self.assertEqual(cache.get(analytics_cache.lock_key(self.key)), 'someone-else')

    def test_two_simultaneous_requests_build_only_once(self):
        calls = []

        def slow_build():
            calls.append(1)
            time.sleep(0.3)
            return ['roster']

        results = []
        threads = [
            threading.Thread(target=lambda: results.append(
                analytics_cache.cached_build(self.key, slow_build, poll_seconds=0.02)))
            for _ in range(2)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(5)
        self.assertEqual(len(calls), 1)
        self.assertEqual(results, [['roster'], ['roster']])

    @override_settings(LEARNER_ANALYTICS_CACHE_SECONDS=900)
    def test_fresh_copy_lasts_fifteen_minutes(self):
        with mock.patch.object(analytics_cache.cache, 'set', wraps=cache.set) as setter:
            analytics_cache.cached_build(self.key, lambda: ['x'])
        timeouts = {call.args[0]: call.args[2] for call in setter.call_args_list}
        self.assertEqual(timeouts[self.key], 900)
        self.assertEqual(timeouts[analytics_cache.stale_key(self.key)], 24 * 3600)


def _qs(rows):
    """A fake queryset chain ending in values_list() -> rows."""
    chain = mock.MagicMock()
    chain.filter.return_value = chain
    chain.values.return_value = chain
    chain.annotate.return_value = chain
    chain.values_list.return_value = rows
    return chain


def _profile(pid, name, enrolment_id, entries):
    return SimpleNamespace(id=pid, username=name, full_name=name, enrolment_id=enrolment_id,
                           programme='Data L4', training_plan_progress=entries)


def _fake_roster(count):
    profiles = []
    for index in range(count):
        entries = [
            {'kind': 'quiz', 'achievedScore': (index % 7) + 1, 'totalScore': 10,
             'submittedAt': f'2026-11-{(index % 28) + 1:02d}T10:00:00'},
            {'kind': 'component', 'submittedAt': f'2026-12-0{(index % 4) + 1}T09:00:00'},
        ]
        profiles.append(_profile(100 + index, f'Learner {index:04d}', 5000 + index, entries))
    return profiles


def _serialize(row, refresh_live_snapshots=True):
    assert refresh_live_snapshots is False
    return {
        'name': row.username, 'cohortName': 'C1', 'coachName': 'Coach', 'status': 'on-track',
        'riskFlags': [], 'otjhCompleted': row.id % 50, 'otjhTarget': 100, 'ksbProgress': row.id % 100,
        'ksbProgressAvailable': True, 'evidenceCompletedCount': 1, 'evidenceCount': 3,
    }


class BatchedBuilderTests(TestCase):
    """build_learner_analytics gives the same rows in the same order for any batch size."""

    def _build(self, roster, batch_size, batches_seen=None):
        by_id = {row.id: row for row in roster}

        def batches(profile_ids, size):
            if batches_seen is not None:
                batches_seen.append(size)
            for start in range(0, len(profile_ids), size):
                yield [by_id[pid] for pid in profile_ids[start:start + size]]

        keys = [(row.id, row.enrolment_id) for row in roster]
        intervention = SimpleNamespace(enrolment_id='5003', action='call', employer_notified=True, intervention_date=None)
        points_qs = _qs([('5000', 40), ('5001', 15)])
        clubs_qs = _qs([('5002', 2)])
        interventions = mock.MagicMock()
        interventions.objects.filter.return_value.order_by.return_value = [intervention]
        attendance = [{'learner_id': 101, 'x': 1}, {'learner_id': 101, 'x': 2}]
        summary = {'attendanceRate': 80, 'present': 4, 'sessions': 5, 'absent': 1,
                   'consecutiveMissed': 0, 'lastSessionDate': '2026-12-01'}
        with mock.patch('coach_api.views.all_learner_profile_keys', return_value=keys), \
                mock.patch('coach_api.views.iter_learner_profile_batches', side_effect=batches), \
                mock.patch('coach_api.views.serialize_caseload_learner', side_effect=_serialize), \
                mock.patch('learner_api.teams_attendance.fetch_verified_teams_attendance_rows', return_value=attendance), \
                mock.patch('learner_api.attendance._summarize_attendance', return_value=summary), \
                mock.patch.object(views, 'PointsGrant') as points, \
                mock.patch.object(views, 'ClubMembership') as clubs, \
                mock.patch.object(views, 'AttendanceIntervention', interventions), \
                mock.patch.object(views, 'compute_engagement_score', side_effect=lambda *a: sum(v or 0 for v in a) % 101):
            points.objects = points_qs
            clubs.objects = clubs_qs
            return views.build_learner_analytics(batch_size=batch_size)

    def test_same_rows_and_order_for_every_batch_size(self):
        roster = _fake_roster(503)
        single_pass = self._build(roster, batch_size=10_000)
        self.assertEqual(len(single_pass), 503)
        for size in (1, 7, 200):
            with self.subTest(batch_size=size):
                self.assertEqual(self._build(roster, batch_size=size), single_pass)
        self.assertEqual([row['name'] for row in single_pass], [row.username for row in roster])

    def test_row_fields_come_from_the_sidecars(self):
        rows = {row['id']: row for row in self._build(_fake_roster(6), batch_size=2)}
        self.assertEqual(rows['5000']['points'], 40)
        self.assertEqual(rows['5002']['clubActivity'], 2)
        self.assertEqual(rows['5003']['attendanceAction'], 'call')
        self.assertIsNone(rows['5004']['messageResponse'])  # Dev retired legacy chat; preserve the API field.
        self.assertEqual(rows['5001']['attendanceRate'], 80)  # profile 101 has attendance
        self.assertIsNone(rows['5000']['attendanceRate'])
        self.assertEqual(rows['5000']['quizAverage'], 10)

    def test_default_batch_size_is_200(self):
        seen = []
        self._build(_fake_roster(3), batch_size=None, batches_seen=seen)
        self.assertEqual(seen, [200])

    def test_empty_roster(self):
        with mock.patch('coach_api.views.all_learner_profile_keys', return_value=[]):
            self.assertEqual(views.build_learner_analytics(), [])


class ProfileBatchTests(TestCase):
    """coach_api.views.iter_learner_profile_batches keeps order and skips blank names."""

    def test_batches_keep_the_requested_order(self):
        from coach_api import views as coach_views

        rows = {pid: SimpleNamespace(id=pid, username=('' if pid == 3 else f'L{pid}')) for pid in range(1, 8)}
        queried = []

        def fake_filter(id__in):
            queried.append(list(id__in))
            result = mock.MagicMock()
            result.prefetch_related.return_value = [rows[pid] for pid in reversed(id__in)]  # DB order differs
            return result

        with mock.patch.object(coach_views, 'get_learner_db_alias', return_value='default'), \
                mock.patch.object(coach_views, '_all_learner_profile_prefetches', return_value=[]), \
                mock.patch.object(coach_views.LearnerProfile, 'objects') as objects:
            objects.filter.side_effect = fake_filter
            batches = list(coach_views.iter_learner_profile_batches([5, 1, 3, 7, 2, 6], batch_size=4))

        self.assertEqual(queried, [[5, 1, 3, 7], [2, 6]])
        self.assertEqual([[row.id for row in batch] for batch in batches], [[5, 1, 7], [2, 6]])

    def test_keys_skip_learners_without_a_name(self):
        from coach_api import views as coach_views

        with mock.patch.object(coach_views.LearnerProfile, 'objects') as objects, \
                mock.patch('coach_api.caseload_placement.placement_ids_named', return_value=['P-1']) as named:
            queryset = objects.exclude.return_value
            queryset.filter.return_value = queryset
            queryset.order_by.return_value.values_list.return_value = [(2, 20, 'Ann'), (1, 10, '  '), (3, 30, 'Bo')]
            self.assertEqual(coach_views.all_learner_profile_keys(programme='Data'), [(2, 20), (3, 30)])
        # The profile holds placement ids, not names: the name is matched in
        # curriculum, exactly as fetch_all_learner_profiles does.
        named.assert_called_once_with('programme_id', 'Data', queryset.db)
        queryset.filter.assert_called_once_with(programme_id__in=['P-1'])

    def test_profile_filters_and_prefetches_name_real_model_relations(self):
        # Mocked querysets accept any name, so a renamed relation only failed
        # live (HTTP 500). Resolve every name against the model itself.
        from django.core.exceptions import FieldDoesNotExist
        from coach_api import views as coach_views
        from learner_api.models import LearnerProfile

        LearnerProfile.objects.filter(programme_id__in=['P-1'], cohort_id__in=['C-1']).query
        with mock.patch.object(coach_views, 'learner_activity_events_relation_exists', return_value=False):
            lookups = coach_views._all_learner_profile_prefetches('default')
        for lookup in lookups:
            model = LearnerProfile
            for part in lookup.split('__'):
                try:
                    field = model._meta.get_field(part)
                except FieldDoesNotExist:
                    self.fail(f'{lookup!r}: {model.__name__} has no relation {part!r}')
                model = field.related_model


@override_settings(CACHES=LOCMEM, LEARNER_ANALYTICS_WAIT_SECONDS=0)
class ViewTests(TestCase):
    def setUp(self):
        cache.clear()

    def _get(self, path='/engagement_api/learner-analytics/'):
        request = RequestFactory().get(path)
        with mock.patch.object(views, 'staff_error', return_value=None):
            return views.learner_analytics(request)

    def test_preparing_answers_503_with_retry_after(self):
        cache.set(analytics_cache.lock_key('engagement:learner-analytics::'), 'other', 60)
        response = self._get()
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response['Retry-After'], '15')
        self.assertIn(b'"code": "preparing"', response.content)

    def test_cache_key_is_per_filter(self):
        cache.set('engagement:learner-analytics:Data:', [{'id': 'data-only'}])
        response = self._get('/engagement_api/learner-analytics/?programme=Data')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'data-only', response.content)
        with mock.patch.object(views, 'build_learner_analytics', return_value=[{'id': 'everyone'}]) as build:
            response = self._get()
        build.assert_called_once_with(None, None)
        self.assertIn(b'everyone', response.content)
