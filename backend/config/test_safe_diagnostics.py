"""Only synthetic credentials; no connections or external effects."""
import io
import sys
from unittest import TestCase

from django.test import RequestFactory, override_settings
from django.views.debug import get_exception_reporter_class

from config.safe_diagnostics import REDACTED, RedactingStream, redact, redact_text


class DiagnosticTests(TestCase):
    def test_connection_urls_dsn_and_provider_tokens_are_removed(self):
        for text in (
            'postgresql://fixture:synthetic-password@example.invalid/db?sslmode=require',
            'postgres://fixture:synthetic-password@example.invalid/db',
            'https://fixture:synthetic-password@example.invalid/path',
            'host=example.invalid password=synthetic-password dbname=fixture',
            'https://example.invalid/blob?sig=synthetic-password&sv=1',
            'AccountKey=synthetic-password;EndpointSuffix=example.invalid',
        ):
            with self.subTest(format=text.split(':', 1)[0][:12]):
                self.assertNotIn('synthetic-password', redact_text(text))

    def test_nested_settings_and_unusual_connection_names(self):
        result = redact({'NEW_ENDPOINT_URL': 'synthetic-secret',
                         'OLD_PRIMARY_DATABASE_URL': 'synthetic-secret',
                         'OPTIONS': {'password': 'synthetic-secret'}, 'tests_run': 8})
        self.assertNotIn('synthetic-secret', str(result))
        self.assertEqual(result['tests_run'], 8)

    def test_stream_handles_split_writes_and_flushes(self):
        output = io.StringIO()
        stream = RedactingStream(output)
        stream.write('Failure: postgre')
        stream.flush()
        stream.write('sql://fixture:synthetic-password@example.invalid/db\n')
        stream.finish()
        self.assertEqual(output.getvalue(), 'Failure: ' + REDACTED + '\n')

    @override_settings(DEBUG=True, NEW_ENDPOINT_URL='postgresql://fixture:synthetic-password@example.invalid/db',
                       OLD_PRIMARY_DATABASE_URL='postgresql://fixture:synthetic-password@example.invalid/db',
                       DEFAULT_EXCEPTION_REPORTER_FILTER='config.safe_diagnostics.CredentialSafeExceptionReporterFilter')
    def test_debug_html_and_text_hide_nonstandard_settings_and_locals(self):
        request = RequestFactory().get('/synthetic-error/')
        opaque_local = 'synthetic-password'
        try:
            raise RuntimeError('Synthetic diagnostic failure')
        except RuntimeError:
            reporter = get_exception_reporter_class(request)(request, *sys.exc_info())
            for rendered in (reporter.get_traceback_html(), reporter.get_traceback_text()):
                # The source line itself includes the synthetic literal, so
                # inspect settings and frame values separately below.
                self.assertNotIn('postgresql://fixture:', rendered)
            data = reporter.get_traceback_data()
            self.assertEqual(data['settings']['NEW_ENDPOINT_URL'], REDACTED)
            self.assertEqual(data['settings']['OLD_PRIMARY_DATABASE_URL'], REDACTED)
            frame = next(f for f in data['frames'] if f['function'] == 'test_debug_html_and_text_hide_nonstandard_settings_and_locals')
            self.assertNotIn(opaque_local, str(frame['vars']))
