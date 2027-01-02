"""Authorization cases with synthetic facts; the runner forbids all database/network I/O."""
from copy import deepcopy
from datetime import date
import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.db import DatabaseError
from django.test import SimpleTestCase, RequestFactory
from old_otjh.service import ServiceError
from . import studio_eligibility as eligibility, dashboard_weekly as weekly


class EligibilityTests(SimpleTestCase):
    def setUp(self):
        self.mid = sorted(eligibility.STAKEHOLDER_MODULES)[0]
        self.source = SimpleNamespace(pk=7)
        self.owner = {'id': 10, 'learner_type': 'commercial'}
        self.plan = {'modules': [{'id': self.mid, 'title': 'Renamed module'}, {'id': 'OTHER', 'title': 'Risk Management'}],
            'weeks': [{'id': 'slot:selected:1', 'moduleId': self.mid, 'weekId': 'W1'}],
            'selectedWeek': {'weekId': 'slot:selected:1', 'activities': []}}
        self.enterContext(patch.object(eligibility.canonical_learning, 'require_profile', return_value=self.owner))
        self.read = self.enterContext(patch.object(weekly, 'read_dashboard_weekly', return_value=self.plan))
        self.assigned = self.enterContext(patch.object(eligibility, '_effective_plan_ids', return_value=[self.mid]))
        self.rows = self.enterContext(patch.object(eligibility.canonical_learning, 'query', return_value=[{
            'module_catalogue_id': self.mid, 'start_date': date(2026, 9, 1), 'end_date': date(2027, 1, 31)}]))
        self.enterContext(patch.object(eligibility.timezone, 'localdate', return_value=date(2026, 12, 29)))

    def resolve(self, kind='commercial'):
        return eligibility.resolve_eligibility(kind, 7, source=self.source)

    def test_all_reviewed_ids_both_kinds_without_title_authorization(self):
        for kind in ('commercial', 'apprenticeship'):
            self.owner['learner_type'] = kind
            for mid in eligibility.RISK_MODULES | eligibility.STAKEHOLDER_MODULES:
                with self.subTest(kind=kind, module=mid):
                    self.plan['weeks'][0]['moduleId'] = mid
                    self.assigned.return_value = [mid]
                    self.assertEqual(self.resolve(kind), {'eligible': True, 'moduleId': mid})
        self.read.assert_called_with(self.source, 7, module_navigation=True, prefer_current=True, include_actions=False,
                                     selection_only=True)

    def test_unrelated_current_module_wins_over_assigned_eligible_module(self):
        self.plan['weeks'][0]['moduleId'] = 'OTHER'
        self.assigned.return_value = ['OTHER', self.mid]
        self.assertEqual(self.resolve(), {'eligible': False, 'moduleId': None})
        self.rows.assert_not_called()

    def test_historical_membership_empty_plan_and_free_course_are_not_grants(self):
        for assigned in ([], ['free-course:Risk Management'], ['OTHER']):
            with self.subTest(assigned=assigned):
                self.assigned.return_value = assigned
                self.assertFalse(self.resolve()['eligible'])
        self.plan['selectedWeek'] = None
        self.assertFalse(self.resolve()['eligible'])

    def test_missing_deleted_ambiguous_undated_past_and_future_records_fail_closed(self):
        current = self.rows.return_value[0]
        for rows in ([], [current, current], [{**current, 'start_date': None}],
                [{**current, 'end_date': None}], [{**current, 'end_date': date(2026, 12, 18)}],
                [{**current, 'start_date': date(2027, 1, 1)}]):
            with self.subTest(rows=rows):
                self.rows.return_value = rows
                self.assertFalse(self.resolve()['eligible'])
        self.assertIn('deleted_at IS NULL', self.rows.call_args.args[0])
        self.assertIn('is_programme_deleted', self.rows.call_args.args[0])

    def test_delivery_boundaries_are_inclusive_in_business_timezone(self):
        for day in (date(2026, 9, 1), date(2027, 1, 31)):
            with patch.object(eligibility.timezone, 'localdate', return_value=day) as today:
                self.assertTrue(self.resolve()['eligible'])
                self.assertEqual(str(today.call_args.kwargs['timezone']), 'Europe/London')

    def test_kind_and_identity_failures_remain_errors(self):
        for kind in ('apprenticeship', 'unknown'):
            with self.assertRaises(ServiceError) as error:
                self.resolve(kind)
            self.assertEqual(error.exception.status, 404)
        self.read.side_effect = DatabaseError('offline')
        with self.assertRaises(DatabaseError):
            self.resolve()

    def test_requested_module_cannot_override_current_selection(self):
        with patch.object(eligibility, 'resolve_eligibility', return_value={'eligible': True, 'moduleId': self.mid}):
            self.assertEqual(eligibility.require_studio_module('commercial', 7), self.mid)
            with self.assertRaises(ServiceError) as error:
                eligibility.require_studio_module('commercial', 7, sorted(eligibility.RISK_MODULES)[0])
            self.assertEqual(error.exception.status, 404)
        with patch.object(eligibility, 'resolve_eligibility', return_value={'eligible': False, 'moduleId': None}):
            with self.assertRaises(ServiceError) as error:
                eligibility.require_studio_module('commercial', 7, self.mid)
            self.assertEqual(error.exception.status, 403)

    def test_risk_current_assignment_gate_with_isolated_delivery_fixtures(self):
        risk = sorted(eligibility.RISK_MODULES)[0]
        active = {'module_catalogue_id': risk, 'start_date': date(2026, 9, 1), 'end_date': date(2027, 1, 31)}
        for kind in ('commercial', 'apprenticeship'):
            with self.subTest(kind=kind):
                self.owner['learner_type'] = kind
                self.plan['weeks'][0]['moduleId'] = risk
                self.assigned.return_value = [risk]
                self.rows.return_value = [active]
                self.assertEqual(eligibility.require_studio_module(kind, 7, risk, source=self.source), risk)
                with self.assertRaises(ServiceError) as wrong_module:
                    eligibility.require_studio_module(kind, 7, self.mid, source=self.source)
                self.assertEqual(wrong_module.exception.status, 404)
                for records, assignments in (([active], []), ([], [risk]),
                        ([{**active, 'end_date': date(2026, 12, 18)}], [risk]),
                        ([{**active, 'start_date': date(2027, 1, 1)}], [risk])):
                    self.rows.return_value, self.assigned.return_value = records, assignments
                    with self.assertRaises(ServiceError) as denied:
                        eligibility.require_studio_module(kind, 7, risk, source=self.source)
                    self.assertEqual(denied.exception.status, 403)


class EligibilityEndpointTests(SimpleTestCase):
    def test_roles_ownership_both_kinds_and_private_response(self):
        for kind in ('commercial', 'apprenticeship'):
            for role, subject, status in ((None, None, 401), ('employer', 7, 403), ('learner', 8, 404),
                    ('learner', 7, 200), ('staff', 9, 200), ('admin', 9, 200)):
                with self.subTest(kind=kind, role=role, subject=subject):
                    account = SimpleNamespace(id=1, role=role, subject_id=subject) if role else None
                    request = RequestFactory().get(f'/learner_api/studio/{kind}/7/eligibility/')
                    request.login_account = account
                    with patch('login.permissions.authenticate_request', return_value=account), \
                         patch.object(eligibility, 'resolve_eligibility', return_value={'eligible': False, 'moduleId': None}) as read:
                        response = eligibility.studio_eligibility(request, kind=kind, pk=7)
                    self.assertEqual(response.status_code, status)
                    self.assertEqual(read.call_count, int(status == 200))
                    if status == 200:
                        self.assertFalse(json.loads(response.content)['eligible'])
                        self.assertEqual(response['Cache-Control'], 'private, no-store')

    def test_failed_lookup_does_not_fabricate_ineligibility(self):
        account = SimpleNamespace(id=1, role='learner', subject_id=7)
        request = RequestFactory().get('/eligibility/')
        request.login_account = account
        with patch('login.permissions.authenticate_request', return_value=account), \
             patch.object(eligibility, 'resolve_eligibility', side_effect=DatabaseError('offline')):
            response = eligibility.studio_eligibility(request, kind='commercial', pk=7)
        self.assertEqual(response.status_code, 503)
        self.assertNotIn('eligible', json.loads(response.content))

    def test_chat_preserves_cross_learner_denial_without_the_main_release_gate(self):
        from .studio_ai import views
        account = SimpleNamespace(id=1, role='learner', subject_id=8)
        for method in ('post',):
            request = getattr(RequestFactory(), method)('/ai/', data=json.dumps({
                'selection': {'moduleId': 'M1', 'weekId': 'slot:M1:1'},
                'messages': [{'role': 'user', 'content': 'Explain risk management.'}]}) if method == 'post' else {}, content_type='application/json')
            request.login_account = account
            request._dont_enforce_csrf_checks = True
            with patch.object(views, 'authenticate_request', return_value=account), \
                 patch.object(eligibility, 'require_studio_module') as gate, \
                 patch.object(views, 'resolve', side_effect=ServiceError('Not assigned', 'not_found', 404)), \
                 patch.object(views, 'configured_client') as provider, \
                 patch.object(views.intelligence, 'answer', return_value=None) as factual:
                response = views.chat(request, 'commercial', 7)
            self.assertEqual(response.status_code, 404)
            gate.assert_not_called()
            provider.assert_not_called()
            factual.assert_not_called()


class StudioProjectionEligibilityTests(SimpleTestCase):
    def test_home_cannot_select_another_learner_kind(self):
        with patch.object(weekly.canonical_learning, 'require_profile', return_value={'id': 10, 'learner_type': 'apprenticeship'}), \
             patch.object(eligibility, 'require_studio_module') as gate, \
             patch.object(weekly, 'read_weekly_learning') as read:
            with self.assertRaises(ServiceError) as error:
                weekly.read_dashboard_weekly(SimpleNamespace(pk=7), 7, home_projection=True, studio_kind='commercial')
            self.assertEqual(error.exception.status, 404)
            gate.assert_not_called()
            read.assert_not_called()

    def test_studio_rechecks_after_revocation_even_when_tab_cache_is_enabled(self):
        account = SimpleNamespace(id=1, role='learner', subject_id=7)
        model = MagicMock()
        model.DoesNotExist = type('Missing', (Exception,), {})
        request = RequestFactory().get('/learner_api/studio/commercial/7/home/')
        request.login_account = account
        with patch.dict('os.environ', {'LEARNER_RESPONSE_CACHE_SECONDS': '30'}), \
             patch('login.permissions.authenticate_request', return_value=account), \
             patch.dict(weekly.SOURCE_MODELS, {'commercial': model}), \
             patch.object(weekly, 'read_dashboard_weekly', side_effect=[{'modules': [], 'weeks': [], 'selectedWeek': None},
                ServiceError('No longer eligible', 'studio_ineligible', 403)]) as read:
            self.assertEqual(weekly.dashboard_weekly(request, kind='commercial', pk=7, home_projection=True).status_code, 200)
            self.assertEqual(weekly.dashboard_weekly(request, kind='commercial', pk=7, home_projection=True).status_code, 403)
            self.assertEqual(read.call_count, 2)

    def test_studio_and_tab_keep_dev_navigation_without_the_release_gate(self):
        payload = {'modules': [{'id': 'M1'}, {'id': 'M2'}], 'weeks': [], 'selectedWeek': None}
        source = SimpleNamespace(pk=7, _canonical_training_plan=[{'moduleId': 'M1'}, {'moduleId': 'M2'}])
        with patch.object(weekly.canonical_learning, 'require_profile', return_value={'id': 10, 'learner_type': 'commercial'}), \
             patch.object(weekly, 'learner_profile_for_source', return_value=SimpleNamespace(pk=10, enrolment_id=7)), \
             patch.object(weekly, 'read_weekly_learning', side_effect=lambda *a, **k: deepcopy(payload)) as read, \
             patch.object(eligibility, 'require_studio_module', return_value='M1') as gate:
            self.assertEqual(weekly.read_dashboard_weekly(source, 7), payload)
            gate.assert_not_called()
            result = weekly.read_dashboard_weekly(source, 7, home_projection=True, module_navigation=True)
            self.assertEqual(result['modules'], [{'id': 'M1'}, {'id': 'M2'}])
            self.assertIsNone(read.call_args.kwargs['module_id'])
            gate.assert_not_called()
            self.assertTrue(read.call_args.kwargs['prefer_current'])
