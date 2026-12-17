"""Native MCM hours credit without a database or external services."""
import ast
import json
import sys
import types
import unittest
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

import curriculum_api.review_management.infrastructure as infrastructure


SOURCE = Path(__file__).parent / 'monthly_activity' / 'infrastructure' / 'native_mcm_otjh.py'


def load_functions(scope, names):
    nodes = [node for node in ast.parse(SOURCE.read_text(encoding='utf-8')).body
             if isinstance(node, ast.FunctionDef) and node.name in names]
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(SOURCE), 'exec'), scope)


class NativeMcmHoursTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.existing = []
        self.guard = Mock()
        self.hours = 2.5
        self.template = {'review_type_id': 'REVT-MCM', 'name': 'Monthly Coaching Meeting'}
        self.instance = {'id': 'REVI-1', 'review_template_id': 'REVTPL-1', 'learner_id': 31,
                         'status': 'completed', 'completed_at': datetime(2026, 11, 2, 1, tzinfo=timezone.utc)}

        def query(sql, params):
            self.calls.append((sql, params))
            if 'FROM learners WHERE id=' in sql:
                return [{'id': 31, 'enrolment_id': 42, 'aptem_id': None}]
            if 'canonical_activity_key=' in sql:
                return self.existing
            if 'INSERT INTO learner_progress_entries' in sql:
                return [{'id': 101}]
            if 'UPDATE learners SET completed_hours=' in sql:
                return []
            raise AssertionError(sql)

        self.scope = {'datetime': datetime, 'utc_timezone': timezone, 'Decimal': Decimal,
                      'UK': ZoneInfo('Europe/London'), 'BASIS': 'native-review:configured-hours',
                      'json': json, 'connection': SimpleNamespace(vendor='sqlite', in_atomic_block=True),
                      'query': query, 'table': lambda name: name,
                      'require_mcm_credit_month': self.guard}
        load_functions(self.scope, {'completed_instant', 'record_completion'})
        self.review_types = types.ModuleType('curriculum_api.review_management.infrastructure.type_rows')
        self.review_types.REVIEW_TYPE_CODE_MCM = 'mcm'
        self.review_types.get_review_type = Mock(return_value={'code': 'mcm'})
        self.reviews = types.ModuleType('curriculum_api.review_management.infrastructure.template_rows')
        self.reviews.get_review_template_row = Mock(side_effect=lambda *args, **kwargs: self.template)
        self.review_otjh = types.ModuleType('curriculum_api.review_management.domain.otjh_rules')
        self.review_otjh.template_otjh_hours = Mock(side_effect=lambda _: self.hours)

    def credit(self):
        with patch.dict(sys.modules, {'curriculum_api.review_management.infrastructure.type_rows': self.review_types,
                                      'curriculum_api.review_management.infrastructure.template_rows': self.reviews,
                                      'curriculum_api.review_management.domain.otjh_rules': self.review_otjh}), \
                patch.object(infrastructure, 'type_rows', self.review_types, create=True), \
                patch.object(infrastructure, 'template_rows', self.reviews, create=True):
            self.scope['record_completion'](self.instance)

    def test_completed_native_mcm_credits_completion_month_once(self):
        self.credit()
        self.guard.assert_called_once_with({'id': 31, 'enrolment_id': 42, 'aptem_id': None}, '2026-11')
        insert = next((sql, params) for sql, params in self.calls if 'INSERT INTO learner_progress_entries' in sql)
        self.assertIn('native_review', insert[0])
        self.assertIn('2026-11', insert[1])
        self.assertIn(Decimal('9000.0'), insert[1])
        self.assertEqual(sum('UPDATE learners SET completed_hours=' in sql for sql, _ in self.calls), 1)

        self.existing = [{'id': 101}]
        self.credit()
        self.assertEqual(sum('INSERT INTO learner_progress_entries' in sql for sql, _ in self.calls), 1)

    def test_other_review_types_and_zero_hour_mcm_do_not_credit(self):
        self.review_types.get_review_type.return_value = {'code': 'progress_review'}
        self.credit()
        self.review_types.get_review_type.return_value = {'code': 'mcm'}
        self.hours = 0
        self.credit()
        self.assertFalse(self.calls)

    def test_administrative_month_closure_prevents_credit_and_completion_transaction(self):
        self.guard.side_effect = ValueError('This Activity Log month is locked.')
        with self.assertRaisesRegex(ValueError, 'locked'):
            self.credit()
        self.assertFalse(any('INSERT INTO learner_progress_entries' in sql for sql, _ in self.calls))


if __name__ == '__main__':
    unittest.main()
