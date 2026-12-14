"""Credential-safe exception reports and local regression diagnostics."""
import re

REDACTED = '[REDACTED]'
SENSITIVE_NAME = re.compile(r'API|AUTH|TOKEN|KEY|SECRET|PASS|SIGNATURE|COOKIE|CREDENTIAL|URL|DSN|CONNECTION', re.I)
CONNECTION_URL = re.compile(r'\b(?:postgres(?:ql)?|mysql|mariadb|redis|rediss|amqp|amqps)://[^\s<>\"\']+', re.I)
USERINFO_URL = re.compile(r'\b[a-z][a-z0-9+.-]*://[^\s/@<>]+:[^\s/@<>]+@[^\s<>\"\']+', re.I)
PASSWORD = re.compile(r"(?i)\b(password|passwd|pwd|token|secret|accountkey|sig)\s*[=:]\s*(?:'[^']*'|\"[^\"]*\"|[^\s;&<>]+)")


def redact_text(value):
    text = CONNECTION_URL.sub(REDACTED, str(value))
    text = USERINFO_URL.sub(REDACTED, text)
    return PASSWORD.sub(lambda match: match.group(1) + '=' + REDACTED, text)


def redact(value):
    if isinstance(value, dict):
        return {key: REDACTED if SENSITIVE_NAME.search(str(key)) else redact(item)
                for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact(item) for item in value]
    return redact_text(value) if isinstance(value, str) else value


class RedactingStream:
    """Buffer partial writes so a split URL cannot evade the stream scrubber."""
    def __init__(self, target):
        self.target = target
        self.pending = ''

    def write(self, value):
        self.pending += value
        while '\n' in self.pending:
            line, self.pending = self.pending.split('\n', 1)
            self.target.write(redact_text(line) + '\n')
        return len(value)

    def flush(self):
        # TextTestRunner flushes after partial progress writes. Retain partial
        # lines until finish(), rather than exposing a potentially split URL.
        self.target.flush()

    def finish(self):
        if self.pending:
            self.target.write(redact_text(self.pending))
            self.pending = ''
        self.target.flush()


def install_stream_redaction():
    import atexit
    import sys
    sys.stdout = RedactingStream(sys.stdout)
    sys.stderr = RedactingStream(sys.stderr)
    atexit.register(sys.stdout.finish)
    atexit.register(sys.stderr.finish)


# Django is imported only when its reporter class is requested; plain test
# runners can use redaction without configuring Django or loading credentials.
def __getattr__(name):
    if name == 'CredentialSafeExceptionReporter':
        from django.views.debug import ExceptionReporter

        class CredentialSafeExceptionReporter(ExceptionReporter):
            def get_traceback_html(self):
                return redact_text(super().get_traceback_html())

            def get_traceback_text(self):
                return redact_text(super().get_traceback_text())

        return CredentialSafeExceptionReporter
    if name == 'CredentialSafeExceptionReporterFilter':
        from django.views.debug import SafeExceptionReporterFilter

        class CredentialSafeExceptionReporterFilter(SafeExceptionReporterFilter):
            def is_active(self, request):
                return True

            def cleanse_setting(self, key, value):
                if SENSITIVE_NAME.search(str(key)):
                    return REDACTED
                return redact(super().cleanse_setting(key, value))

            def get_traceback_frame_variables(self, request, tb_frame):
                # A URL may sit in a local with an arbitrary name (e.g. value).
                return [(key, REDACTED) for key in tb_frame.f_locals]

        return CredentialSafeExceptionReporterFilter
    raise AttributeError(name)
