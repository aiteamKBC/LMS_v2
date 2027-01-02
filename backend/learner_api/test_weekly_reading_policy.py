from datetime import date, datetime, timedelta, timezone
from unittest import TestCase
from unittest.mock import patch
import json
from types import SimpleNamespace
from django.test import RequestFactory

from old_otjh.service import ServiceError
from .weekly_reading_policy import capped_sessions, completed_required, date_status, observed_seconds, require_recording_date
from . import weekly_reading
from .weekly_bridge import first_target


class WeeklyReadingPolicyTests(TestCase):
    def setUp(self):
        self.at = datetime(2026, 12, 29, 10, tzinfo=timezone.utc)
        self.ms = int(self.at.timestamp()*1000)
        self.context = {'moduleId': 'M1'}

    def test_only_completed_required_work_qualifies(self):
        for hours, status, expected in [(0, 'completed', False), (1, 'not-started', False),
                                         (1, 'completed', True), (None, 'completed', False)]:
            self.assertEqual(completed_required({'selectedWeek': {'activities': [dict(expectedHours=hours, status=status)]}}), expected)
        self.assertFalse(completed_required({}))

    def test_actual_time_caps_and_replays_across_sessions_and_months(self):
        first = capped_sessions([], {}, 'first', [[self.ms, self.ms+600000]], self.context)
        self.assertEqual(observed_seconds(first), 600)
        self.assertEqual(capped_sessions([], first, 'first', [[self.ms, self.ms+600000]], self.context), first)
        january = int(datetime(2027, 1, 1, 10, tzinfo=timezone.utc).timestamp()*1000)
        second = capped_sessions([], first, 'second', [[january, january+600000]], self.context)
        self.assertEqual(observed_seconds(second), 900)
        self.assertEqual(second['2027-01']['second']['milliseconds'], 300000)
        self.assertEqual(capped_sessions([], second, 'third', [[january+600000, january+900000]], self.context), second)

    def test_existing_credit_and_pending_evidence_do_not_double_count(self):
        first = capped_sessions([], {}, 'first', [[self.ms, self.ms+600000]], self.context)
        row = dict(reporting_month='2026-12', actual_seconds=600, source_payload={'sessions': first['2026-12']})
        result = capped_sessions([row], first, 'next', [[self.ms+600000, self.ms+1200000]], self.context)
        self.assertEqual(observed_seconds(result), 900)
        row['actual_seconds'] = 1800
        self.assertEqual(capped_sessions([row], first, 'next', [[self.ms+600000, self.ms+1200000]], self.context), first)

    def test_fractions_accumulate_without_fabricating_fifteen_minutes(self):
        draft = capped_sessions([], {}, 'first', [[self.ms, self.ms+600]], self.context)
        self.assertEqual(observed_seconds(draft), 0)
        draft = capped_sessions([], draft, 'second', [[self.ms+600, self.ms+1200]], self.context)
        self.assertEqual(observed_seconds(draft), 1)

    def test_holiday_requires_valid_past_date_and_retains_actual_observation(self):
        holidays = {self.at.date(): [{'label': 'Selected holiday'}]}
        blocked = date_status(self.context, self.at, holidays=holidays)
        self.assertTrue(blocked['dateRequired'])
        self.assertEqual(blocked['validation']['reason'], 'holiday')
        self.assertTrue(date_status(self.context, self.at, self.at.isoformat(), holidays=holidays)['dateRequired'])
        self.assertTrue(date_status(self.context, self.at, (self.at+timedelta(days=1)).isoformat(), holidays=holidays)['dateRequired'])
        self.assertFalse(date_status(self.context, self.at, '2026-12-28T10:00:00', holidays=holidays)['dateRequired'])
        context = {**self.context, 'declaredAt': '2026-11-30T10:00:00+00:00'}
        draft = capped_sessions([], {}, 'first', [[self.ms, self.ms+5000]], context)
        self.assertEqual(draft['2026-11']['first']['start'], self.ms)
        self.assertEqual(observed_seconds(draft), 5)

    def test_day_change_requires_review_and_open_weekday_hours_are_preserved(self):
        with self.assertRaises(ServiceError):
            require_recording_date({**self.context, 'recordingDay': '2026-12-28'}, self.at, holidays={})
        saturday = datetime(2027, 1, 2, 10, tzinfo=timezone.utc)
        self.assertTrue(date_status(self.context, saturday, holidays={})['dateRequired'])
        self.assertFalse(date_status(self.context, self.at.replace(hour=20), holidays={})['dateRequired'])

    def test_cohort_calendar_is_used_instead_of_global_holidays(self):
        with patch('learner_api.weekly_reading_policy.module_holidays', return_value={}) as holidays:
            date_status(self.context, self.at)
        holidays.assert_called_once_with('M1')

    def test_bridge_hours_add_to_the_original_activity_without_changing_retake_or_completion_counts(self):
        from .retake_timing import native_choices
        from .weekly_hours import module_activity_hours
        from .canonical_learning import metrics_from_records
        base = dict(learner_id=1,module_ref='M1',component_ref='R1',component_title='Required',kind='component',
                    accepted=True,actual_seconds=120,submitted_at=self.at,source_system='',ksbs=[])
        original = dict(base,id=1,source_payload={})
        retry = dict(base,id=2,actual_seconds=180,source_payload={'retakeTimeChoice':'retry'},submitted_at=self.at+timedelta(minutes=5))
        bridge = dict(base,id=3,kind='activity_event',actual_seconds=60,source_system='studio_weekly_bridge',source_payload={})
        records = native_choices([original,retry,bridge],[original,retry,bridge])
        self.assertEqual(sorted(row['actual_seconds'] for row in records),[60,180])
        self.assertAlmostEqual(module_activity_hours(records,[{'id':'M1'}])['M1']['components']['R1'],240/3600)
        with patch('learner_api.journal_sources.enabled', return_value=False):
            metrics = metrics_from_records(records,{})
        self.assertEqual(metrics['programme']['completed'],1)
        self.assertAlmostEqual(metrics['otjh']['actual'],round(240/3600,4))

    def test_first_target_uses_chronological_evidence_not_curriculum_order(self):
        activities = {'later':dict(title='Later'), 'first':dict(title='First')}
        target = first_target([dict(id=1,component_ref='first'), dict(id=2,component_ref='later')],activities)
        self.assertEqual(target['componentId'],'first')


class WeeklyReadingDateEndpointTests(TestCase):
    def setUp(self):
        self.at = datetime(2027, 1, 2, 10, tzinfo=timezone.utc)
        self.enterContext(patch('django.utils.timezone.now', return_value=self.at))
        self.enterContext(patch('learner_api.weekly_reading_policy.module_holidays', return_value={}))
        self.scope = self.enterContext(patch('learner_api.weekly_reading.scope', return_value={'moduleId': 'M1', 'weekId': 'W1'}))
        self.issue = self.enterContext(patch('learner_api.time_tracking.issue_tracking_session', return_value={'trackingToken': 'synthetic'}))
        self.enterContext(patch('login.permissions._auth_gate_enabled', return_value=True))
        self.auth = self.enterContext(patch('login.permissions.authenticate_request', return_value=SimpleNamespace(role='learner', subject_id=201)))

    def request(self, method, declared=None):
        factory = RequestFactory()
        request = (factory.get('/', {'activityId': 'week:M1:W1'}) if method == 'GET' else
                   factory.post('/', json.dumps({'activityId': 'week:M1:W1', 'timingProtocol': 1, 'declaredCompletedAt': declared}), content_type='application/json'))
        return weekly_reading.start(request, kind='commercial', pk=201)

    def test_closed_day_preview_does_not_start_and_invalid_date_cannot_issue(self):
        response = self.request('GET')
        self.assertEqual(response.status_code, 200)
        self.assertTrue(json.loads(response.content)['dateRequired'])
        for declared in (None, self.at.isoformat(), '2027-01-04T10:00:00'):
            response = self.request('POST', declared)
            self.assertEqual(response.status_code, 409)
            self.assertEqual(json.loads(response.content)['code'], 'reading_date_required')
        self.issue.assert_not_called()

    def test_valid_date_is_bound_to_signed_context_and_exposed_for_recovery(self):
        response = self.request('POST', '2026-12-31T14:00:00')
        self.assertEqual(response.status_code, 200)
        context = self.issue.call_args.kwargs['context']
        self.assertEqual(context['recordingDay'], '2027-01-02')
        self.assertEqual(context['declaredAt'], '2026-12-31T14:00:00+00:00')
        self.assertEqual(json.loads(response.content)['readingDeclaredAt'], context['declaredAt'])

    def test_foreign_learner_staff_and_signed_out_cannot_read_or_start(self):
        for account, expected in [(SimpleNamespace(role='learner', subject_id=202), 404),
                                  (SimpleNamespace(role='admin', subject_id=201), 403), (None, 401)]:
            self.auth.return_value = account
            for method in ('GET', 'POST'):
                self.assertEqual(self.request(method).status_code, expected)
        self.scope.assert_not_called()
        self.issue.assert_not_called()
