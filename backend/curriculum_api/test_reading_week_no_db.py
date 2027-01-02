"""Reading-week regression cases with synthetic rows, no database or network."""
from copy import deepcopy
from datetime import date, datetime
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from django.core.signing import Signer
from django.test import SimpleTestCase

import curriculum_api
from . import reading_week as rw
from .component_schedule import normalise_component_type
from .live_holiday_policy import without_new_closed_live, with_closed_weeks
from .catalogue.tests.parity.composition_test_support import composition_fixture


class ReadingWeekTests(TestCase):
    def setUp(self):
        self.module = {'module_catalogue_id': 'MOD-A', 'group_id': 'group', 'cohort_id': 'cohort'}
        self.v = SimpleNamespace(
            frontend_component_type=lambda value: value.replace('_', '-'),
            stored_component_type=normalise_component_type,
            ModuleAuthoringValidationError=ValueError,
            module_structure_uses_session_rows=lambda *args: False,
            module_stored_session_count=lambda *_: 1, delivery_days_per_week=lambda *_: 2,
            module_week_boundary_mode=lambda *_: None, fetch_group_row=lambda *_: {},
            module_session_clock=lambda *args, **kwargs: ('12:00', '13:00', 60),
            calendar_clock_to_utc_iso=lambda *args: '2027-03-31T11:00:00Z',
            AUTHORING_COMPONENTS_TABLE='components',
        )
        self.enterContext(patch.object(curriculum_api, 'views', self.v, create=True))
        self.enterContext(patch('socket.socket.connect', side_effect=AssertionError('Network forbidden')))
        self.enterContext(patch.object(rw, '_signer', return_value=Signer(key='synthetic-test', fallback_keys=[])))
        self.enterContext(patch('curriculum_api.delivery_calendar.date_non_delivery_reason', return_value=''))
        self.day = '2027-03-31'
        self.holiday = '2027-03-29'
        self.plan = with_closed_weeks({'sessions': [{'weekNumber': 1, 'date': self.day}],
            'slots': [{'date': day, 'day': name, 'weekNumber': 1, 'type': 'reading-week'}
                      for day, name in [(self.holiday, 'Monday'), (self.day, 'Wednesday')]]},
            {self.holiday: [{'startDate': self.holiday, 'endDate': self.holiday, 'label': 'Holiday'}]}, self.holiday)
        self.enterContext(patch('curriculum_api.live_holiday_policy.module_closure_plan', return_value=self.plan))
        self.live = {'id': 'COMP-L', 'type': 'live-session',
                     'settings': {rw.REQUEST: 'COMP-L', 'sessionDate': self.day}}
        self.recording = {'id': 'COMP-R', 'type': 'recording-placeholder',
                          'settings': {'linkedLiveSessionComponentId': 'COMP-L'}}
        self.actor = Mock(return_value=SimpleNamespace(id='staff-id', role='staff'))
        self.enterContext(patch.dict('sys.modules', {'login.sessions': SimpleNamespace(authenticate_request=self.actor)}))

    def save(self, *components, stored=()):
        return without_new_closed_live(self.module, [{'id': 'W', 'components': list(components)}],
                                       stored, request=object())[0]['components']

    def approve(self):
        self.assertEqual(self.save(self.live, self.recording), [self.live, self.recording])
        return dict(id='COMP-L', week_id='W', type='live_session', settings_json=deepcopy(self.live['settings']))

    def test_approved_pair_survives_reload_and_tampered_client_metadata(self):
        row = self.approve()
        self.assertNotIn(rw.REQUEST, row['settings_json'])
        self.assertEqual(rw.verified(self.module, row)['by'], 'staff-id')
        self.live['settings'][rw.APPROVAL] = 'invented'
        self.save(self.live, self.recording, stored=[row])
        self.assertEqual(self.live['settings'], row['settings_json'])
        self.actor.assert_called_once()

    def test_no_new_orphan_even_if_the_browser_skipped_the_live(self):
        with self.assertRaisesRegex(ValueError, 'linked live session'):
            self.save(self.recording)
        del self.live['settings'][rw.REQUEST]
        with self.assertRaisesRegex(ValueError, 'linked live session'):
            self.save(self.live, self.recording)
        with self.assertRaisesRegex(ValueError, 'needs confirmation'):
            self.save(self.live, {'type': 'quiz'})
        self.assertEqual(self.save({'type': 'quiz'}), [{'type': 'quiz'}])

    def test_holiday_and_non_delivery_date_are_blocked(self):
        for day in (self.holiday, '2027-04-01'):
            with self.assertRaisesRegex(ValueError, 'available teaching day'):
                self.save({**self.live, 'settings': {rw.REQUEST: 'COMP-L', 'sessionDate': day}})

    def test_requires_staff_even_if_the_client_claims_approval(self):
        for account in [None, SimpleNamespace(id='other', role='learner'), SimpleNamespace(id='other', role='employer')]:
            self.actor.return_value = account
            with self.assertRaisesRegex(ValueError, 'authorised'):
                self.save(deepcopy(self.live), self.recording)

    def test_admin_can_confirm_friday_and_invalid_proof_cannot_open_another_date(self):
        self.actor.return_value = SimpleNamespace(id='admin-id', role='admin')
        self.day = '2027-04-02'
        self.plan['slots'][-1].update(date=self.day, day='Friday')
        self.live['settings']['sessionDate'] = self.day
        row = self.approve()
        self.assertEqual(rw.verified(self.module, row)['by'], 'admin-id')
        row['settings_json'][rw.APPROVAL] += 'invalid'
        self.assertIsNone(rw.verified(self.module, row))

    def test_scope_and_dates_do_not_transfer(self):
        row = self.approve()
        for key in ('group_id', 'module_catalogue_id', 'cohort_id'):
            self.assertIsNone(rw.verified({**self.module, key: 'different'}, row))
        for key in ('id', 'week_id'):
            self.assertIsNone(rw.verified(self.module, {**row, key: 'different'}))
        self.live['settings']['sessionDate'] = '2027-04-01'
        with self.assertRaisesRegex(ValueError, 'approved date'):
            self.save(self.live, stored=[row])

    def test_duplicate_day_rejected_regardless_of_input_order(self):
        for reverse in (False, True):
            pending = deepcopy(self.live)
            another = dict(id='COMP-B', type='live-session', settings={'sessionDate': self.day})
            with self.assertRaisesRegex(ValueError, 'available teaching day'):
                self.save(*([pending, another] if reverse else [another, pending]))

    def test_new_holiday_disables_booking_but_leaves_existing_data(self):
        row = self.approve()
        self.v.authoring_fetch_all = lambda *args, **kwargs: [row]
        self.plan['closedWeeks'][0]['holidays'].append({'startDate': self.day})
        self.assertEqual(rw.approved_days(self.module, self.plan), {})
        self.assertEqual(self.save(self.live, self.recording, stored=[row]), [self.live, self.recording])

    def test_withdrawal_is_authorised_and_audited_after_commit(self):
        row = self.approve()
        callbacks = []
        self.v.transaction = SimpleNamespace(on_commit=callbacks.append)
        self.assertEqual(self.save(stored=[row]), [])
        self.assertEqual(self.actor.call_count, 2)
        self.assertEqual(len(callbacks), 1)
        with self.assertLogs(rw.logger):
            callbacks[0]()

    def test_booking_protected_and_calendar_slot_is_scoped(self):
        row = self.approve()
        self.v.authoring_fetch_all = lambda *args, **kwargs: [row]
        self.assertEqual(rw.approved_days(self.module, self.plan), {self.day: 'COMP-L'})
        self.plan.update(weeks=[{'weekNumber': 1}], sessions=[])
        rw.project_calendar_exceptions(self.module, self.plan)
        self.assertEqual([slot['type'] for slot in self.plan['slots']], ['reading-week', 'live-session'])
        self.assertEqual(self.plan['sessions'][0]['date'], self.day)
        row['settings_json']['teamsOccurrenceId'] = 'synthetic'
        with self.assertRaisesRegex(ValueError, 'booked Teams'):
            self.save(stored=[row])


class ReadingWeekCalendarTests(SimpleTestCase):
    def test_actual_planner_and_teams_guard_in_both_week_modes(self):
        from . import views as v
        from .live_holiday_policy import module_closure_plan
        holidays = [dict(holiday_date=date(2027, 3, d), source='gov.uk', title='Holiday',
                         id=f'england-and-wales:2027-03-{d}') for d in (26, 29)]
        self.enterContext(patch('socket.socket.connect', side_effect=AssertionError('Network forbidden')))
        self.enterContext(composition_fixture(v, 'get_holiday_rows_safe', return_value=holidays))
        self.enterContext(composition_fixture(v, 'fetch_cohort_row', return_value={}))
        self.enterContext(composition_fixture(v, 'fetch_group_row', return_value={}))
        self.assertTrue(v.england_non_delivery_reason('2027-03-29'))
        request = SimpleNamespace(login_account=SimpleNamespace(id='staff', role='staff'))
        module = dict(module_catalogue_id='MOD-A', group_id='GRP-A', cohort_id='COH-A',
                      start_date='2027-01-04', end_date='2027-04-25', weeks_number=16, sessions_number=16,
                      session_start_time='12:00', session_end_time='13:00')
        module['holidayCalendar'] = {
            'effectivePolicy': {'country': 'GB', 'observePublicHolidays': True,
                'weekendDays': ['Saturday', 'Sunday'], 'excludedHolidayIds': [], 'manualHolidays': []},
            'effectiveHolidays': holidays,
        }
        self.enterContext(composition_fixture(v, 'authoring_module_exists', return_value=module))
        rows = []
        self.enterContext(composition_fixture(v, 'authoring_fetch_all', return_value=rows))

        def guard(*targets):
            return v.teams_non_delivery_reason(targets, module_catalogue_id='MOD-A')

        for mode in ('', 'calendar'):
            dates = [v.serialize_holiday_row(item) for item in holidays] if mode else holidays
            self.enterContext(composition_fixture(v, 'module_cohort_selected_holidays', return_value=dates))
            for weekday, day in [('Wednesday', '2027-03-31'), ('Friday', '2027-04-02')]:
                with self.subTest(mode=mode, day=day):
                    rows.clear()
                    module.update(week_boundary_mode=mode, week_starts_on='Monday' if mode else '',
                                  session_week_day=weekday)
                    self.assertEqual([w['weekNumber'] for w in module_closure_plan(module)['closedWeeks']], [12, 13])
                    weeks = [dict(id=f'WEEK-{i + 1}', components=[]) for i in range(16)]
                    settings = v.normalise_component_settings_payload('live-session',
                        dict(sessionDate=day, readingWeekRequest='COMP-A'))
                    weeks[12]['components'] = [
                        dict(id='COMP-A', type='live-session', settings=settings),
                        dict(id='COMP-B', type='recording-placeholder', settings=dict(linkedLiveSessionComponentId='COMP-A')),
                    ]
                    target = dict(start=datetime.fromisoformat(day + 'T11:00:00+00:00'), componentId='COMP-A')
                    self.assertTrue(guard(target))
                    saved = without_new_closed_live(module, weeks, [], request=request)
                    self.assertEqual(len(saved[12]['components']), 2)
                    stored = v.normalise_component_settings_payload('live-session', deepcopy(settings))
                    self.assertEqual(stored['sessionDateTimeUtc'], target['start'].isoformat())
                    rows.append(dict(id='COMP-A', type='live_session', week_id='WEEK-13', settings_json=stored))
                    self.assertEqual(guard(target), '')
                    self.assertTrue(guard(dict(target, componentId='COMP-C')))
                    self.assertTrue(guard(target, target))
                    plan = module_closure_plan(module)
                    self.assertEqual([s['date'] for s in plan['sessions']].count(day), 1)
                    reloaded = without_new_closed_live(module, weeks, rows, request=request)
                    self.assertEqual(len(reloaded[12]['components']), 2)
