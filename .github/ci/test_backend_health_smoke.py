"""Exercise the deployment probe with synthetic responses and owned loopback HTTP."""
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys
from threading import Thread
import unittest
from unittest.mock import patch

import backend_health_smoke as probe


READY = {'ok': True, 'database': {'ok': True, 'error': None},
         'email': {'configured': False}, 'microsoftSso': {'configured': False}}


class ResponseTests(unittest.TestCase):
    def test_real_readiness_does_not_require_optional_email_or_sso(self):
        probe.validate_response(200, 'application/json; charset=utf-8', json.dumps(READY).encode())

    def test_html_even_with_status_200_is_rejected(self):
        with self.assertRaises(probe.HealthCheckError):
            probe.validate_response(200, 'text/html', b'<!doctype html><title>App</title>')

    def test_malformed_or_false_readiness_never_passes(self):
        for payload in (None, [], {}, {'ok': 'true', 'database': {'ok': True}},
                        {'ok': 1, 'database': {'ok': True}}, {'ok': False},
                        {'ok': True}, {'ok': True, 'database': {'ok': False}},
                        {'ok': True, 'database': {'ok': 'true'}},
                        {'ok': True, 'database': {'ok': True, 'error': 'failed'}}):
            with self.subTest(payload=payload), self.assertRaises(probe.HealthCheckError):
                probe.validate_response(200, 'application/json', json.dumps(payload).encode())

    def test_error_status_invalid_json_and_oversized_bodies_are_rejected(self):
        for status, body in ((503, json.dumps(READY).encode()), (200, b'not JSON'),
                             (200, b'\xff'), (200, b' ' * (probe.MAX_RESPONSE_BYTES + 1))):
            with self.subTest(status=status, size=len(body)), self.assertRaises(probe.HealthCheckError):
                probe.validate_response(status, 'application/json', body)

    def test_invalid_site_urls_cannot_send_a_request(self):
        with patch.object(probe, 'build_opener', side_effect=AssertionError('No network expected')):
            for url in ('file:///health', 'https://user:password@example.invalid',
                        'https://example.invalid?token=secret', 'https://example.invalid#fragment'):
                with self.subTest(url=url), self.assertRaises(probe.HealthCheckError):
                    probe.check_backend_health(url)

    def test_network_failures_are_sanitized(self):
        with patch.object(probe, 'build_opener') as opener:
            opener.return_value.open.side_effect = probe.URLError('synthetic-private-host/password')
            with self.assertRaises(probe.HealthCheckError) as result:
                probe.check_backend_health('https://example.invalid')
        self.assertNotIn('synthetic-private', str(result.exception))


class TransportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.status, cls.content_type, cls.body = 200, 'application/json', json.dumps(READY).encode()
        cls.requests = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                cls.requests.append((self.path, self.headers.get('Accept'), self.headers.get('Cache-Control')))
                self.send_response(cls.status)
                self.send_header('Content-Type', cls.content_type)
                self.send_header('Location', '/sign-in')
                self.end_headers()
                self.wfile.write(cls.body)

            def log_message(self, *_args):
                pass

        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        cls.thread = Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f'http://127.0.0.1:{cls.server.server_port}'

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)

    def setUp(self):
        type(self).status, type(self).content_type = 200, 'application/json'
        type(self).body = json.dumps(READY).encode()
        self.requests.clear()

    def test_probe_uses_existing_api_readiness_route_and_bypasses_cache(self):
        probe.check_backend_health(self.base + '/')
        self.assertEqual(self.requests, [('/login_api/health/', 'application/json', 'no-cache, no-store')])

    def test_redirect_is_not_followed_to_a_successful_login_or_spa_page(self):
        type(self).status = 302
        with self.assertRaises(probe.HealthCheckError):
            probe.check_backend_health(self.base)
        self.assertEqual(len(self.requests), 1)

    def test_http_errors_fail_without_exposing_the_response_body(self):
        type(self).status, type(self).body = 503, b'synthetic-secret'
        with self.assertRaises(probe.HealthCheckError) as result:
            probe.check_backend_health(self.base)
        self.assertNotIn('synthetic-secret', str(result.exception))

    def test_command_exit_code_propagates_database_failure_without_logging_body(self):
        type(self).body = json.dumps({'ok': False, 'database': {'ok': False, 'error': 'synthetic-secret'}}).encode()
        result = subprocess.run([sys.executable, str(Path(probe.__file__)), self.base],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 1)
        self.assertIn('::error::', result.stdout)
        self.assertNotIn('synthetic-secret', result.stdout + result.stderr)

    def test_command_accepts_genuine_readiness(self):
        output = StringIO()
        with patch.object(sys, 'argv', ['probe', self.base]), redirect_stdout(output):
            self.assertEqual(probe.main(), 0)
        self.assertIn('PASS', output.getvalue())


if __name__ == '__main__':
    unittest.main()
