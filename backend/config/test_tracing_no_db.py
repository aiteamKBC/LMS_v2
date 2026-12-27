"""config/tracing.py and its use in config/observability.py and docker-entrypoint.sh."""

import json
import logging
import os
import subprocess
from pathlib import Path
from unittest import TestCase

from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.sdk.trace.sampling import ALWAYS_OFF

from config import tracing
from config.observability import JsonLogFormatter


def _tracer(sampler=None):
    exporter = InMemorySpanExporter()
    provider = TracerProvider(sampler=sampler) if sampler else TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    return provider.get_tracer('test'), exporter


class ApiFromPathTests(TestCase):
    def test_api_names(self):
        self.assertEqual(tracing.api_from_path('/learner_api/courses/'), 'learner')
        self.assertEqual(tracing.api_from_path('/login_api/login/'), 'login')
        self.assertEqual(tracing.api_from_path('/coach_api/qms/x'), 'coach')
        self.assertEqual(tracing.api_from_path('/api/calendar/'), 'shared')
        self.assertEqual(tracing.api_from_path('/django_admin/'), 'other')
        self.assertEqual(tracing.api_from_path(''), 'other')
        self.assertEqual(tracing.api_from_path('/_api/'), 'other')


class TraceIdTests(TestCase):
    def test_xray_format(self):
        self.assertEqual(tracing.xray_trace_id(0x5759e988bd862e3fe1be46a994272793),
                         '1-5759e988-bd862e3fe1be46a994272793')
        self.assertEqual(tracing.xray_trace_id(0), '')

    def test_no_span_means_no_trace_id(self):
        self.assertEqual(tracing.current_trace_id(), '')
        tracing.annotate_request('/learner_api/x/')  # no error without a span

    def test_trace_id_and_api_tag_inside_a_span(self):
        tracer, exporter = _tracer()
        with tracer.start_as_current_span('request') as span:
            tracing.annotate_request('/learner_api/courses/')
            expected = tracing.xray_trace_id(span.get_span_context().trace_id)
            self.assertEqual(tracing.current_trace_id(), expected)
        (finished,) = exporter.get_finished_spans()
        self.assertEqual(finished.attributes[tracing.API_ATTRIBUTE], 'learner')

    def test_unsampled_span_gives_no_trace_id(self):
        tracer, _ = _tracer(ALWAYS_OFF)
        with tracer.start_as_current_span('request'):
            tracing.annotate_request('/learner_api/courses/')
            self.assertEqual(tracing.current_trace_id(), '')


class LogLineTests(TestCase):
    def _line(self):
        record = logging.LogRecord('x', logging.INFO, __file__, 1, 'hello', None, None)
        return json.loads(JsonLogFormatter().format(record))

    def test_log_line_has_trace_id_only_when_traced(self):
        self.assertNotIn('trace_id', self._line())
        tracer, _ = _tracer()
        with tracer.start_as_current_span('request'):
            line = self._line()
            self.assertEqual(line['trace_id'], tracing.current_trace_id())
            self.assertTrue(line['trace_id'].startswith('1-'))


class EntrypointTests(TestCase):
    """docker-entrypoint.sh wraps only the web server, and only when asked."""

    ENTRYPOINT = Path(__file__).resolve().parent.parent / 'docker-entrypoint.sh'

    def _command(self, *argv, **env):
        script = self.ENTRYPOINT.read_text().replace('exec "$@"', 'echo "$@"')
        result = subprocess.run(['sh', '-c', script, 'entrypoint', *argv], capture_output=True, text=True,
                                env={'PATH': os.environ['PATH'], 'MIGRATION_REPORT': 'off', **env}, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def test_off_by_default(self):
        self.assertEqual(self._command('python', '-m', 'config.serve'), 'python -m config.serve')

    def test_web_server_traced_when_enabled(self):
        self.assertEqual(self._command('python', '-m', 'config.serve', OTEL_ENABLED='true'),
                         'opentelemetry-instrument python -m config.serve')
        self.assertEqual(self._command('uvicorn', 'config.asgi:application', OTEL_ENABLED='true'),
                         'opentelemetry-instrument uvicorn config.asgi:application')

    def test_traced_server_gets_the_settings_module(self):
        # Without it the Django instrumentation configures empty settings and
        # every worker fails to start
        script = self.ENTRYPOINT.read_text().replace('exec "$@"', 'echo "$DJANGO_SETTINGS_MODULE"')
        result = subprocess.run(['sh', '-c', script, 'entrypoint', 'python', '-m', 'config.serve'],
                                capture_output=True, text=True, timeout=10,
                                env={'PATH': os.environ['PATH'], 'MIGRATION_REPORT': 'off', 'OTEL_ENABLED': 'true'})
        self.assertEqual(result.stdout.strip(), 'config.settings')

    def test_tracing_errors_never_reach_requests_or_logs(self):
        from unittest import mock
        with mock.patch.object(tracing._trace, 'get_current_span', side_effect=AttributeError('no context')):
            self.assertEqual(tracing.current_trace_id(), '')
            tracing.annotate_request('/learner_api/x/')

    def test_other_commands_never_traced(self):
        self.assertEqual(self._command('python', 'manage.py', 'process_session_results', OTEL_ENABLED='true'),
                         'python manage.py process_session_results')
