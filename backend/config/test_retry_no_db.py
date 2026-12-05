"""config/retry.py: one retry rule for outbound calls (V2 step H5)."""

import io
from unittest import TestCase
from urllib import error as urllib_error

from config.retry import is_transient, retry_after_seconds, retry_call


def _http_error(code, retry_after=None):
    headers = {'Retry-After': retry_after} if retry_after is not None else {}
    return urllib_error.HTTPError('https://example.test', code, 'x', headers, io.BytesIO(b''))


class _Clock:
    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


def _failing(*errors, result='ok'):
    calls = []

    def func(**kwargs):
        calls.append(kwargs)
        if len(calls) <= len(errors):
            raise errors[len(calls) - 1]
        return result
    return func, calls


class RetryCallTests(TestCase):
    def _run(self, func, **kwargs):
        clock = _Clock()
        kwargs.setdefault('jitter', lambda: 1.0)
        return retry_call(func, sleep=clock.sleep, clock=clock, **kwargs), clock

    def test_success_needs_no_retry(self):
        func, calls = _failing()
        result, clock = self._run(func)
        self.assertEqual((result, len(calls), clock.sleeps), ('ok', 1, []))

    def test_retries_server_and_network_errors_with_backoff(self):
        func, calls = _failing(_http_error(503), urllib_error.URLError('down'))
        result, clock = self._run(func)
        self.assertEqual(result, 'ok')
        self.assertEqual(len(calls), 3)
        self.assertEqual(clock.sleeps, [0.5, 1.0])

    def test_jitter_shortens_the_wait(self):
        func, _ = _failing(_http_error(502))
        _, clock = self._run(func, jitter=lambda: 0.0)
        self.assertEqual(clock.sleeps, [0.25])

    def test_gives_up_after_three_tries(self):
        func, calls = _failing(*[_http_error(500)] * 5)
        with self.assertRaises(urllib_error.HTTPError):
            self._run(func)
        self.assertEqual(len(calls), 3)

    def test_client_errors_are_not_retried(self):
        for code in (400, 401, 403, 404, 409, 422):
            func, calls = _failing(_http_error(code))
            with self.assertRaises(urllib_error.HTTPError):
                self._run(func)
            self.assertEqual(len(calls), 1, code)

    def test_other_exceptions_are_not_retried(self):
        func, calls = _failing(ValueError('bad json'))
        with self.assertRaises(ValueError):
            self._run(func)
        self.assertEqual(len(calls), 1)

    def test_honours_short_retry_after(self):
        func, _ = _failing(_http_error(429, retry_after='3'))
        result, clock = self._run(func)
        self.assertEqual((result, clock.sleeps), ('ok', [3.0]))

    def test_long_retry_after_goes_back_to_the_caller(self):
        func, calls = _failing(_http_error(429, retry_after='120'))
        with self.assertRaises(urllib_error.HTTPError):
            self._run(func)
        self.assertEqual(len(calls), 1)

    def test_time_budget_stops_retries_and_shortens_timeout(self):
        func, calls = _failing(TimeoutError(), TimeoutError())
        result, clock = self._run(func, timeout=15, max_elapsed=16, base_delay=1.0)
        self.assertEqual(result, 'ok')
        # 16 s budget: 15, then 15 (1 s waited), then 13 (3 s waited)
        self.assertEqual([c['timeout'] for c in calls], [15, 15, 13.0])

        func, calls = _failing(TimeoutError(), TimeoutError())
        with self.assertRaises(TimeoutError):
            self._run(func, max_elapsed=0.4)  # the first 0.5 s wait would pass the budget
        self.assertEqual(len(calls), 1)

    def test_custom_retryable(self):
        func, calls = _failing(KeyError('x'))
        result, _ = self._run(func, retryable=lambda exc: isinstance(exc, KeyError))
        self.assertEqual((result, len(calls)), ('ok', 2))


class ClassifyTests(TestCase):
    def test_is_transient(self):
        self.assertTrue(is_transient(_http_error(503)))
        self.assertTrue(is_transient(_http_error(429)))
        self.assertTrue(is_transient(urllib_error.URLError('x')))
        self.assertTrue(is_transient(ConnectionResetError()))
        self.assertFalse(is_transient(_http_error(404)))
        self.assertFalse(is_transient(RuntimeError()))

    def test_httpx_errors(self):
        import httpx
        request = httpx.Request('GET', 'https://example.test')
        self.assertTrue(is_transient(httpx.ConnectTimeout('slow', request=request)))
        response = httpx.Response(503, request=request)
        self.assertTrue(is_transient(httpx.HTTPStatusError('x', request=request, response=response)))
        response = httpx.Response(400, request=request)
        self.assertFalse(is_transient(httpx.HTTPStatusError('x', request=request, response=response)))

    def test_retry_after_forms(self):
        self.assertEqual(retry_after_seconds(_http_error(429, '5')), 5.0)
        self.assertIsNone(retry_after_seconds(_http_error(429)))
        self.assertIsNone(retry_after_seconds(_http_error(429, 'soon')))
        self.assertEqual(retry_after_seconds(_http_error(429, 'Wed, 21 Oct 2015 07:28:00 GMT')), 0.0)
