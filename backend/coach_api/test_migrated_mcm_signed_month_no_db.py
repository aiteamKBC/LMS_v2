"""MCM OTJH month guards without a database or live integrations."""
import ast
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import curriculum_api
import old_otjh
from .migrated_reviews import review_family


SOURCE = Path(__file__).parent / 'reviews' / 'infrastructure' / 'migrated_otjh.py'


def load_functions(scope, names):
    nodes = [node for node in ast.parse(SOURCE.read_text(encoding='utf-8')).body
             if isinstance(node, ast.FunctionDef) and node.name in names]
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(SOURCE), 'exec'), scope)


class ServiceError(Exception):
    pass


class MigratedMcmSignedMonthTests(unittest.TestCase):
    def setUp(self):
        self.owner = {'id': 31, 'aptem_id': 456}
        self.locks = []
        self.roles = []
        self.events = []
        self.audit = []

        def query(sql, params):
            if 'learner_monthly_locks' in sql:
                return self.locks
            if 'learner_monthly_signatures' in sql:
                return self.roles
            if 'manual_month_finalization_events' in sql:
                return self.events
            if 'monthly_audit_signoffs' in sql:
                return self.audit
            raise AssertionError(sql)

        self.scope = {'query': query, 'table': lambda name: name}
        load_functions(self.scope, {'require_mcm_credit_month'})

    def check(self):
        return self.scope['require_mcm_credit_month'](self.owner, '2026-10')

    def test_mcm_hours_are_allowed_after_one_or_both_log_signatures(self):
        self.roles = [{'signer_role': 'learner'}]
        self.check()
        self.roles.append({'signer_role': 'coach'})
        self.locks = [{'source_system': 'lms'}]
        self.check()

    def test_other_locks_and_incomplete_auto_lock_still_block_mcm(self):
        self.roles = [{'signer_role': 'learner'}, {'signer_role': 'coach'}]
        for lock in ({'source_system': 'admin'}, {'source_system': None}):
            with self.subTest(lock=lock), self.assertRaisesRegex(ValueError, 'locked'):
                self.locks = [lock]
                self.check()
        self.locks = [{'source_system': 'lms'}]
        self.roles = [{'signer_role': 'learner'}]
        with self.assertRaisesRegex(ValueError, 'locked'):
            self.check()

    def test_finalized_and_audit_signed_months_still_block_mcm(self):
        self.events = [{'event_type': 'finalized'}]
        with self.assertRaisesRegex(ValueError, 'finalized'):
            self.check()
        self.events = []
        self.audit = [{'report_month': '2026-10'}]
        with self.assertRaisesRegex(ValueError, 'audit signature'):
            self.check()

    def test_other_review_families_keep_the_existing_signoff_guard(self):
        standard = types.ModuleType('curriculum_api.learner_activity_status')
        standard.require_open_month = Mock(side_effect=ServiceError('This Activity Log month is signed.'))
        service = types.ModuleType('old_otjh.service')
        service.ServiceError = ServiceError
        guard = Mock()
        scope = {'require_mcm_credit_month': guard}
        load_functions(scope, {'require_credit_month'})
        mcm = SimpleNamespace(template_snapshot={'templateSource': {'family': 'MCM'}},
                              migrated_template=SimpleNamespace(review_family='MCM'))
        scope['require_credit_month'](mcm, self.owner, '2026-10', None)
        guard.assert_called_once_with(self.owner, '2026-10')

        review = SimpleNamespace(template_snapshot={'templateSource': {'family': 'PR'}},
                                 migrated_template=SimpleNamespace(review_family='PR'))
        with patch.dict(sys.modules, {'curriculum_api.learner_activity_status': standard,
                                      'curriculum_api.reporting.infrastructure.open_month': standard,
                                      'old_otjh.service': service}), \
                patch.object(curriculum_api, 'learner_activity_status', standard, create=True), \
                patch.object(old_otjh, 'service', service, create=True):
            with self.assertRaisesRegex(ValueError, 'month is signed'):
                scope['require_credit_month'](review, self.owner, '2026-10', None)
        standard.require_open_month.assert_called_once_with(self.owner, '2026-10')

    def test_legacy_review_uses_the_source_family_when_template_is_missing(self):
        guard = Mock()
        scope = {'require_mcm_credit_month': guard, 'review_family': review_family}
        load_functions(scope, {'require_credit_month'})
        overlay = SimpleNamespace(template_snapshot={}, migrated_template=None)
        scope['require_credit_month'](overlay, self.owner, '2026-10', 'Monthly Coaching Meeting')
        guard.assert_called_once_with(self.owner, '2026-10')

    def test_unknown_legacy_review_type_explains_why_credit_cannot_be_saved(self):
        scope = {'review_family': review_family}
        load_functions(scope, {'require_credit_month'})
        overlay = SimpleNamespace(template_snapshot={}, migrated_template=None)
        with self.assertRaisesRegex(ValueError, 'original review type could not be verified'):
            scope['require_credit_month'](overlay, self.owner, '2026-10', '')


if __name__ == '__main__':
    unittest.main()
