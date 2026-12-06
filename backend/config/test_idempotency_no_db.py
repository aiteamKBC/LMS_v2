"""config/idempotency.py: a repeated write gets the first answer (V2 step H5)."""

import json
from types import SimpleNamespace
from unittest.mock import patch

from django.core.cache import cache
from django.http import HttpResponse, JsonResponse, StreamingHttpResponse
from django.test import RequestFactory, SimpleTestCase, override_settings

from config.idempotency import IdempotencyKeyMiddleware

QUIZ = '/learner_api/quizzes/7/submit/'
KEY = 'a1b2c3d4-0000-4000-8000-000000000001'


class _View:
    def __init__(self, response=None):
        self.calls = 0
        self.response = response
        self.during = None

    def __call__(self, request):
        self.calls += 1
        if self.during:
            self.during()
        if self.response is not None:
            return self.response() if callable(self.response) else self.response
        return JsonResponse({'attempt': self.calls}, status=201)


@override_settings(CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
                                       'LOCATION': 'idempotency-tests'}})
class IdempotencyTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.factory = RequestFactory()

    def _request(self, path=QUIZ, key=KEY, body=None, account=1, method='post'):  # post/put/patch
        headers = {'HTTP_IDEMPOTENCY_KEY': key} if key else {}
        request = getattr(self.factory, method)(path, data=json.dumps(body or {'answers': [1, 2]}),
                                                content_type='application/json', **headers)
        request.login_account = SimpleNamespace(pk=account) if account else None
        return request

    def test_second_send_replays_the_first_answer(self):
        view = _View()
        middleware = IdempotencyKeyMiddleware(view)
        first = middleware(self._request())
        second = middleware(self._request())
        self.assertEqual(view.calls, 1)
        self.assertEqual((first.status_code, second.status_code), (201, 201))
        self.assertEqual(json.loads(second.content), {'attempt': 1})
        self.assertEqual(second['Idempotent-Replayed'], 'true')
        self.assertEqual(second['Content-Type'], 'application/json')
        self.assertFalse(first.has_header('Idempotent-Replayed'))

    def test_key_is_per_account_and_path(self):
        view = _View()
        middleware = IdempotencyKeyMiddleware(view)
        middleware(self._request(account=1))
        middleware(self._request(account=2))
        middleware(self._request(path='/learner_api/quizzes/8/submit/'))
        self.assertEqual(view.calls, 3)

    def test_without_header_other_paths_gets_and_anonymous_run_as_normal(self):
        view = _View()
        middleware = IdempotencyKeyMiddleware(view)
        for _ in range(2):
            middleware(self._request(key=None))
            middleware(self._request(path='/learner_api/profile/'))
            middleware(self._request(account=None))
            get = self.factory.get(QUIZ, HTTP_IDEMPOTENCY_KEY=KEY)
            get.login_account = SimpleNamespace(pk=1)
            middleware(get)
        self.assertEqual(view.calls, 8)

    def test_invalid_key_is_refused(self):
        view = _View()
        response = IdempotencyKeyMiddleware(view)(self._request(key='short'))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(view.calls, 0)

    def test_same_key_different_body_is_refused(self):
        view = _View()
        middleware = IdempotencyKeyMiddleware(view)
        middleware(self._request(body={'answers': [1]}))
        response = middleware(self._request(body={'answers': [2]}))
        self.assertEqual(response.status_code, 422)
        self.assertEqual(json.loads(response.content)['code'], 'idempotency_key_reused')
        self.assertEqual(view.calls, 1)

    def test_duplicate_while_running_gets_409(self):
        view = _View()
        middleware = IdempotencyKeyMiddleware(view)
        seen = {}
        view.during = lambda: seen.setdefault('inner', middleware(self._request())) if view.calls == 1 else None
        first = middleware(self._request())
        self.assertEqual(first.status_code, 201)
        self.assertEqual(seen['inner'].status_code, 409)
        self.assertEqual(seen['inner']['Retry-After'], '2')
        self.assertEqual(json.loads(seen['inner'].content)['code'], 'duplicate_in_progress')
        self.assertEqual(view.calls, 1)
        # once finished, the next try is answered from the kept result
        self.assertEqual(middleware(self._request())['Idempotent-Replayed'], 'true')

    def test_failures_are_not_kept(self):
        for response in (JsonResponse({'detail': 'no'}, status=400), JsonResponse({}, status=500),
                         StreamingHttpResponse(iter([b'x']))):
            with self.subTest(status=response.status_code):
                cache.clear()
                view = _View(response=response)
                middleware = IdempotencyKeyMiddleware(view)
                middleware(self._request())
                middleware(self._request())
                self.assertEqual(view.calls, 2)

    def test_responses_with_cookies_or_too_big_are_not_kept(self):
        def with_cookie():
            response = HttpResponse('ok')
            response.set_cookie('kbc_session', 'x')
            return response

        for factory in (with_cookie, lambda: HttpResponse(b'x' * (600 * 1024))):
            cache.clear()
            view = _View(response=factory)
            middleware = IdempotencyKeyMiddleware(view)
            middleware(self._request())
            middleware(self._request())
            self.assertEqual(view.calls, 2)

    def test_view_error_frees_the_key(self):
        calls = []

        def broken(request):
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError('boom')
            return JsonResponse({'ok': True}, status=201)

        middleware = IdempotencyKeyMiddleware(broken)
        with self.assertRaises(RuntimeError):
            middleware(self._request())
        self.assertEqual(middleware(self._request()).status_code, 201)
        self.assertEqual(len(calls), 2)

    def test_cache_down_fails_open(self):
        view = _View()
        middleware = IdempotencyKeyMiddleware(view)
        with patch('config.idempotency._cache_call', side_effect=ConnectionError('down')):
            self.assertEqual(middleware(self._request()).status_code, 201)
            self.assertEqual(middleware(self._request()).status_code, 201)
        self.assertEqual(view.calls, 2)

    def test_uploads_are_matched_without_reading_the_body(self):
        view = _View()
        middleware = IdempotencyKeyMiddleware(view)
        path = '/learner_api/evidence/apprenticeship/3/upload/'
        for _ in range(2):
            request = self.factory.post(path, data={'file': b'x'}, HTTP_IDEMPOTENCY_KEY=KEY)
            request.login_account = SimpleNamespace(pk=1)
            middleware(request)
        self.assertEqual(view.calls, 1)

    @override_settings(IDEMPOTENCY_ENABLED='false')
    def test_switch_off(self):
        view = _View()
        middleware = IdempotencyKeyMiddleware(view)
        middleware(self._request())
        middleware(self._request())
        self.assertEqual(view.calls, 2)

    def test_default_paths_cover_the_listed_writes(self):
        middleware = IdempotencyKeyMiddleware(_View())
        for path in ('/learner_api/quizzes/1/submit/',
                     '/learner_api/student-activity/apprenticeship/1/2/3/attempts/',
                     '/learner_api/student-activity/apprenticeship/1/2/3/attempts/0b8a0f2e-7a1c-4f0e-9d3a-1c2b3d4e5f60/',
                     '/learner_api/reflection/assignment/ai-check/',
                     '/learner_api/meeting-attendance/apprenticeship/4/attend/',
                     '/learner_api/videos/abc/complete/',
                     '/coach_api/coach/marking-queue/0b8a0f2e-7a1c-4f0e-9d3a-1c2b3d4e5f60/ai-feedback',
                     '/coach_api/migrated-reviews/r1/submit'):
            self.assertTrue(any(p.match(path) for p in middleware.paths), path)
        self.assertFalse(any(p.match('/learner_api/reflection/proofread/') for p in middleware.paths))
