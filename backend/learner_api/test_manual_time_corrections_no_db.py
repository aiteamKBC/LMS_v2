"""Signed monthly-log correction guards without a database or app startup."""
import ast
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import learner_api


class ServiceError(Exception):
    def __init__(self, message, code=None, status=None):
        super().__init__(message)
        self.code = code
        self.status = status


def load_functions(scope, names):
    path = Path(__file__).with_name('manual_time_corrections.py')
    nodes = [node for node in ast.parse(path.read_text(encoding='utf-8')).body
             if isinstance(node, ast.FunctionDef) and node.name in names]
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), 'exec'), scope)


class SignedMonthlyLogCorrectionTests(unittest.TestCase):
    def setUp(self):
        self.targets = []
        self.signatures = []
        self.finalizations = []
        self.audit_signatures = []
        self.owner = {'id': 31, 'enrolment_id': 17, 'learner_type': 'commercial', 'aptem_id': 456}
        self.queries = []
        self.repository = SimpleNamespace(query=self.query,
                                          _query_alias=SimpleNamespace(get=lambda: None))
        self.scope = {
            '__name__': 'learner_api.manual_time_corrections', '__package__': 'learner_api',
            'repository': self.repository, 'ServiceError': ServiceError,
            'connections': {'enrolment': SimpleNamespace(vendor='sqlite')},
        }
        load_functions(self.scope, {'require_open_month'})

    def query(self, sql, params):
        self.queries.append(sql)
        if 'WITH requested AS' in sql:
            return [{'month_status': self.targets[0]['month_status'] if self.targets else None,
                     'learner_signed': any(r.get('signer_role') == 'learner' for r in self.signatures),
                     'coach_signed': any(r.get('signer_role') == 'coach' for r in self.signatures)}]
        if 'learner_monthly_targets' in sql:
            return self.targets
        if 'learner_monthly_signatures' in sql:
            return self.signatures
        if 'manual_month_finalization_events' in sql:
            return self.finalizations
        if 'monthly_audit_signoffs' in sql:
            return self.audit_signatures
        raise AssertionError(f'Unexpected query: {sql}')

    def check_month(self):
        return self.scope['require_open_month'](self.owner, '2026-10')

    def test_manual_time_correction_stops_after_either_signature_or_a_lock(self):
        self.signatures = [{'signer_role': 'learner'}]
        with self.assertRaises(ServiceError) as denied:
            self.check_month()
        self.assertEqual(denied.exception.code, 'month_signed')

        self.signatures = [{'signer_role': 'learner'}, {'signer_role': 'coach'}]
        self.targets = [{'month_status': 'locked'}]
        with self.assertRaises(ServiceError) as denied:
            self.check_month()
        self.assertEqual(denied.exception.code, 'month_locked')

    def test_other_locks_and_administrative_finalization_remain_protected(self):
        self.signatures = [{'signer_role': 'learner'}, {'signer_role': 'coach'}]
        for status in ('partially_signed', 'locked'):
            with self.subTest(status=status), self.assertRaises(ServiceError) as denied:
                self.targets = [{'month_status': status}]
                self.check_month()
            self.assertEqual(denied.exception.code,
                             'month_locked' if status == 'locked' else 'month_signed')

        self.targets = []
        self.signatures = []
        self.finalizations = [{'event_type': 'finalized'}]
        with self.assertRaises(ServiceError) as denied:
            self.check_month()
        self.assertEqual(denied.exception.code, 'month_finalized')

        self.finalizations = []
        self.audit_signatures = [{'report_month': '2026-10'}]
        with self.assertRaises(ServiceError) as denied:
            self.check_month()
        self.assertEqual(denied.exception.code, 'month_signed')

    def test_signed_report_does_not_offer_manual_time_correction(self):
        record = {'id': 9, 'deleted_at': None, 'time_tracking_source': 'manual_input',
                  'source_system': None, 'submitted_at': '2026-10-10',
                  'component_link_source': 'direct', 'kind': 'component', 'claimed_seconds': 3600}
        self.repository.query = lambda sql, params: [record]
        self.scope.update(manual_record=lambda item: item == record,
                          revision=lambda item: 'saved-revision')
        load_functions(self.scope, {'annotate'})
        signature = {'signed_at': '2026-11-01', 'url': '/signature.png'}
        report = {'source': 'lms', 'locked': True, 'student_signature': signature,
                  'coach_signature': signature, 'rows': [{'id': 4, 'progress_id': 9}]}
        result = self.scope['annotate']({'_profile': self.owner}, report)
        self.assertNotIn('manual_time', result['rows'][0])
        self.assertIs(result['student_signature'], signature)
        self.assertIs(result['coach_signature'], signature)
        self.assertNotIn('manual_time', report['rows'][0])

    def test_all_roles_use_the_month_signoff_guard(self):
        class StopAtMonthCheck(Exception):
            pass

        seen = []
        def month_check(owner, month):
            seen.append(month)
            raise StopAtMonthCheck

        record = {'id': 9, 'reporting_month': '2026-10', 'submitted_at': '2026-10-10'}
        def correction_query(sql, params):
            if 'SELECT * FROM "Learner".learner_progress_entries' in sql:
                return [record]
            return []

        canonical = types.ModuleType('learner_api.canonical_learning')
        canonical.allocations = lambda item: [{'reporting_month': '2026-10'}]
        scope = {'__name__': 'learner_api.manual_time_corrections', '__package__': 'learner_api',
                 'repository': SimpleNamespace(query=correction_query,
                                               _query_alias=SimpleNamespace(get=lambda: None)),
                 'ServiceError': ServiceError, 'connections': {'enrolment': SimpleNamespace(vendor='sqlite')},
                 'manual_record': lambda item: True, 'revision': lambda item: 'revision',
                 'require_open_month': month_check}
        load_functions(scope, {'correct'})
        with patch.dict(sys.modules, {'learner_api.canonical_learning': canonical}), \
                patch.object(learner_api, 'canonical_learning', canonical, create=True):
            for role, account_role in (
                    ('learner', 'learner'), ('coach', 'coach'),
                    ('admin', 'admin'), ('learner', 'admin')):
                with self.subTest(role=role, account_role=account_role), self.assertRaises(StopAtMonthCheck):
                    scope['correct']({'_profile': self.owner}, role,
                                     SimpleNamespace(role=account_role), '2026-10', 9,
                                     {'seconds': 5400, 'revision': 'revision', 'reason': 'Corrected time'})
                self.assertEqual(seen.pop(), '2026-10')


if __name__ == '__main__':
    unittest.main()
