"""Real availability parsing with synthetic Graph responses; no DB/network IO."""
from copy import deepcopy
from datetime import date, datetime, time, timezone
from inspect import unwrap
import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import RequestFactory, SimpleTestCase

from . import coach_availability as availability
from .outlook_working_hours import working_time_converter


def custom_zone(bias=0):
    return {
        '@odata.type': '#microsoft.graph.customTimeZone',
        'name': 'Customized Time Zone', 'bias': bias,
        'standardOffset': {'time': '02:00:00.0000000', 'dayOccurrence': 5,
                           'dayOfWeek': 'sunday', 'month': 10, 'year': 0},
        'daylightOffset': {'time': '01:00:00.0000000', 'dayOccurrence': 5,
                           'dayOfWeek': 'sunday', 'month': 3, 'year': 0, 'daylightBias': -60},
    }


class OutlookWorkingHoursTests(SimpleTestCase):
    def setUp(self):
        self.owner = 'coach@example.invalid'
        self.schedule = {'scheduleId': self.owner, 'availabilityView': '0' * 96,
                         'workingHours': {'daysOfWeek': ['monday'], 'startTime': '09:30:00.0000000',
                                          'endTime': '12:00:00.0000000', 'timeZone': custom_zone()}}
        records = MagicMock()
        records.exclude.return_value = records
        records.__iter__.side_effect = lambda: iter([])
        for patcher in (
            patch('coach_api.views.microsoft_graph_request', return_value={'value': [self.schedule]}),
            patch('coach_api.models.CoachCalendarEvent.objects.filter', return_value=records),
            patch('learner_api.booking_calendar.booking_date_restriction', return_value=None),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def slots(self, day=date(2030, 7, 1), **kwargs):
        return availability.free_slots(self.owner, day, availability.uk_offset_minutes(day), **kwargs)

    def test_support_accepts_graph_custom_zone_in_winter_and_summer(self):
        for day in (date(2030, 1, 7), date(2030, 7, 1)):
            with self.subTest(day=day):
                slots = self.slots(day)
                self.assertEqual((slots[0], slots[-1]), ('09:30', '11:00'))

    def test_same_schedule_works_for_support_and_catchup_without_changing_their_hours(self):
        self.assertEqual((self.slots(uk_working_hours=True)[0], self.slots(uk_working_hours=True)[-1]),
                         ('09:00', '16:00'))
        self.assertEqual((self.slots()[0], self.slots()[-1]), ('09:30', '11:00'))

    def test_supported_named_zones_use_the_existing_shared_resolver(self):
        for name, first in (('Romance Standard Time', '08:30'), ('Arabian Standard Time', '06:30'),
                            ('Europe/London', '09:30'), ('GMT Standard Time', '09:30')):
            with self.subTest(name=name):
                self.schedule['workingHours']['timeZone'] = {'name': name}
                self.assertEqual(self.slots()[0], first)

    def test_outlook_busy_blocks_and_booking_recheck_still_apply(self):
        self.schedule['availabilityView'] = '0' * 40 + '2' * 4 + '0' * 52
        self.assertEqual(self.slots(), ['11:00'])
        self.assertFalse(availability.coach_session_slot_is_free(self.owner, date(2030, 7, 1), time(10), 60))
        self.assertTrue(availability.coach_session_slot_is_free(self.owner, date(2030, 7, 1), time(11), 60))

    def test_endpoint_returns_slots_for_both_learner_types(self):
        model = MagicMock()
        model.all_learners.filter.return_value.first.return_value = SimpleNamespace(coach_email=self.owner)
        for kind in ('commercial', 'apprenticeship'):
            with self.subTest(kind=kind), \
                    patch.dict('learner_api.learner_detail.SOURCE_MODELS', {kind: model}), \
                    patch('learner_api.identity.learner_profile_for_source', return_value=SimpleNamespace(coach_email=self.owner)):
                request = RequestFactory().get('/slots', {'date': '2030-07-01', 'purpose': 'coach-session',
                                                          'sessionType': 'student-support'})
                response = unwrap(availability.coach_available_slots)(request, kind, 7)
                self.assertEqual(response.status_code, 200, response.content)
                self.assertEqual(json.loads(response.content)['times'][0], '09:30')

    def test_malformed_or_unknown_timezone_remains_unavailable(self):
        broken = custom_zone()
        broken['daylightOffset']['month'] = 13
        for zone in ({'name': 'Unknown/Zone'}, broken, {'@odata.type': '#microsoft.graph.customTimeZone'},
                     {**custom_zone(), 'bias': None}):
            with self.subTest(zone=zone):
                self.schedule['workingHours']['timeZone'] = zone
                with self.assertRaises(availability.AvailabilityUnavailable):
                    self.slots()

    def test_incomplete_free_busy_still_fails_closed(self):
        self.schedule['availabilityView'] = '0'
        with self.assertRaises(availability.AvailabilityUnavailable):
            self.slots()


class CustomWorkingClockTests(SimpleTestCase):
    def test_last_sunday_spring_gap_and_autumn_fold_use_each_endpoint_instant(self):
        # UK changes in 2030: 31 March and 27 October, at 01:00 UTC.
        for day, before, after in ((date(2030, 3, 31), '00:59', '02:00'),
                                   (date(2030, 10, 27), '01:59', '01:00')):
            with self.subTest(day=day):
                convert = working_time_converter(custom_zone(), day)
                self.assertEqual(convert(datetime.combine(day, time(0, 59), timezone.utc)).strftime('%H:%M'), before)
                self.assertEqual(convert(datetime.combine(day, time(1), timezone.utc)).strftime('%H:%M'), after)

    def test_graph_pacific_example_uses_exchange_bias_sign_and_nth_weekday(self):
        spec = custom_zone(480)
        spec['standardOffset'].update(month=11, dayOccurrence=1)
        spec['daylightOffset'].update(month=3, dayOccurrence=2, time='02:00:00')
        for day, expected in ((date(2030, 1, 7), '04:00'), (date(2030, 7, 1), '05:00')):
            convert = working_time_converter(spec, day)
            self.assertEqual(convert(datetime.combine(day, time(12), timezone.utc)).strftime('%H:%M'), expected)

    def test_southern_hemisphere_carries_daylight_time_across_new_year(self):
        spec = custom_zone(-600)
        spec['standardOffset'].update(month=4, dayOccurrence=1, time='03:00:00')
        spec['daylightOffset'].update(month=10, dayOccurrence=1, time='02:00:00')
        for day, expected in ((date(2030, 1, 1), '23:00'), (date(2030, 7, 1), '22:00')):
            convert = working_time_converter(spec, day)
            self.assertEqual(convert(datetime.combine(day, time(12), timezone.utc)).strftime('%H:%M'), expected)

    def test_fixed_offset_and_disabled_daylight_rules_preserve_half_hour_zone(self):
        for spec in ({'bias': -330, 'name': 'Custom fixed'},
                     {'bias': -330, 'standardOffset': {'month': 0}, 'daylightOffset': {'month': 0}}):
            convert = working_time_converter(spec, date(2030, 7, 1))
            self.assertEqual(convert(datetime(2030, 7, 1, 12, tzinfo=timezone.utc)).strftime('%H:%M'), '17:30')

    def test_bad_rules_are_rejected_without_guessing_a_zone(self):
        for field, value in (('month', 0), ('month', 13), ('dayOccurrence', 6), ('year', 2030),
                             ('dayOfWeek', 'unknown'), ('time', '02:00:00Z')):
            with self.subTest(field=field, value=value):
                spec = deepcopy(custom_zone())
                spec['daylightOffset'][field] = value
                with self.assertRaises(ValueError):
                    working_time_converter(spec, date(2030, 7, 1))
        for bias in (True, None, '0', 1440, -1440):
            with self.subTest(bias=bias), self.assertRaises(ValueError):
                working_time_converter(custom_zone(bias), date(2030, 7, 1))

    def test_missing_one_transition_does_not_silently_become_fixed_offset(self):
        spec = custom_zone()
        del spec['daylightOffset']
        with self.assertRaises(ValueError):
            working_time_converter(spec, date(2030, 7, 1))
