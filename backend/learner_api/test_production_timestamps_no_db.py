"""Production UTC-naive curriculum dates must retain their business-day meaning."""
from datetime import date, datetime, timedelta, timezone as utc
from unittest import TestCase
from zoneinfo import ZoneInfo

from django.utils import timezone
from learner_api import alternative_recovery, teams_attendance


class ProductionTimestampTests(TestCase):
    def test_attendance_and_recovery_use_the_same_instant_for_both_storage_types(self):
        with timezone.override('Europe/London'):
            for value in (datetime(2026, 7, 1, 23, 30), datetime(2026, 1, 1, 23, 30),
                          datetime(2026, 3, 29, 1, 30), datetime(2026, 10, 25, 1, 30)):
                aware = value.replace(tzinfo=utc.utc)
                expected = aware.astimezone(ZoneInfo('Europe/London'))
                for convert in (teams_attendance._local_datetime, alternative_recovery._local):
                    with self.subTest(converter=convert.__name__, instant=value):
                        self.assertEqual(convert(value), expected)
                        self.assertEqual(convert(aware), expected)
                        self.assertEqual(convert(value).utcoffset(), expected.utcoffset())
                        self.assertEqual(convert(value).date(), expected.date())
                        self.assertIsNone(convert(None))

    def test_date_filter_uses_exclusive_utc_end_at_dst_boundaries(self):
        with timezone.override('Europe/London'):
            for day, hours in ((date(2026, 3, 29), 23), (date(2026, 10, 25), 25),
                               (date(2026, 7, 2), 24), (date(2026, 1, 2), 24)):
                query = teams_attendance._occurrence_date_filter(day, day)
                lower, upper = query.children
                actual_lower, scheduled_lower = lower.children
                actual_upper, scheduled_upper = upper.children
                self.assertEqual(actual_lower[0], 'actual_start__gte')
                self.assertEqual(actual_upper[0], 'actual_start__lt')
                start, end = actual_lower[1], actual_upper[1]
                self.assertEqual(end-start, timedelta(hours=hours))
                self.assertEqual(start.astimezone(ZoneInfo('Europe/London')).date(), day)
                self.assertEqual(end.astimezone(ZoneInfo('Europe/London')).date(), day+timedelta(days=1))
                self.assertEqual(dict(scheduled_lower.children), {'actual_start__isnull': True, 'scheduled_start__gte': start})
                self.assertEqual(dict(scheduled_upper.children), {'actual_start__isnull': True, 'scheduled_start__lt': end})

    def test_open_date_bounds_and_iso_dates_are_supported(self):
        with timezone.override('Europe/London'):
            self.assertFalse(teams_attendance._occurrence_date_filter())
            self.assertEqual(teams_attendance._occurrence_date_filter('2026-07-02', None),
                             teams_attendance._occurrence_date_filter(date(2026, 7, 2), None))
            self.assertEqual(teams_attendance._occurrence_date_filter(None, '2026-07-02'),
                             teams_attendance._occurrence_date_filter(None, date(2026, 7, 2)))
