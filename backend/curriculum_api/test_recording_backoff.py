"""Provider delay and retry-storm regressions with no database or network."""
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
import unittest
from urllib.error import HTTPError

from .recording_backoff import header_delay, provider_delay, retry_delay


class RecordingBackoffTests(unittest.TestCase):
    def test_provider_cooldown_is_a_floor_even_above_the_normal_backoff_cap(self):
        failure = RuntimeError('private provider detail')
        failure.retry_after = 7200
        self.assertEqual(retry_delay(1, identity='one', failure=failure),7200)
        self.assertEqual(retry_delay(99, identity='one', failure=failure),7200)

    def test_http_date_uses_the_provider_clock_to_tolerate_clock_skew(self):
        server = datetime(2026,11,30,1,0,tzinfo=timezone.utc)
        headers={'date':format_datetime(server),'retry-after':format_datetime(server+timedelta(minutes=15))}
        cause=HTTPError('https://graph.microsoft.com/private',429,'busy',headers,None)
        wrapped=RuntimeError('no private text retained');wrapped.__cause__=cause
        wrapped.retry_after=30
        self.assertEqual(provider_delay(wrapped),900)
        self.assertGreaterEqual(retry_delay(1, identity='recording',failure=wrapped),900)

    def test_bad_headers_and_cause_cycles_cannot_break_queue_release(self):
        for raw in ('nan','inf','-1','invalid','1e999'):
            with self.subTest(raw=raw):self.assertIsNone(header_delay({'Retry-After':raw}))
        error=RuntimeError();error.__cause__=error
        self.assertEqual(provider_delay(error),0)
        error.retry_after=10**1000
        self.assertEqual(provider_delay(error),0)

    def test_backoff_is_bounded_and_spreads_unrelated_jobs_reproducibly(self):
        waits=[retry_delay(4,identity=f'job-{i}') for i in range(20)]
        self.assertGreater(len(set(waits)),1)
        self.assertEqual(waits,[retry_delay(4,identity=f'job-{i}') for i in range(20)])
        for attempt in range(1,100):
            self.assertGreaterEqual(retry_delay(attempt,identity='one'),60)
            self.assertLessEqual(retry_delay(attempt,identity='one'),3600)
