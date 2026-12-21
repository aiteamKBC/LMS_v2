"""Coach MCM to Monthly Logs regressions without app startup or database writes."""
import ast
import json
import sys
import types
import unittest
from contextlib import nullcontext
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import coach_api
from coach_api.tests_support.views_source import coach_views_source
import learner_api


ROOT = Path(__file__).parent.parent


def functions(path, scope, names):
    # views.py is a facade; its code is read together with the modules it moved to.
    source = coach_views_source(encoding='utf-8') if path == 'coach_api/views.py' else (ROOT / path).read_text(encoding='utf-8')
    nodes = [node for node in ast.parse(source).body
             if isinstance(node, ast.FunctionDef) and node.name in names]
    for node in nodes:
        node.decorator_list = []
    exec(compile(ast.Module(body=nodes, type_ignores=[]), path, 'exec'), scope)


class ServiceError(Exception):
    pass


class CoachMcmMonthlyLogTests(unittest.TestCase):
    def test_native_coach_preview_uses_linked_enrolment_and_mcm_month(self):
        profile = SimpleNamespace(enrolment_id=17)
        manager = SimpleNamespace()
        manager.filter = lambda **kwargs: manager
        manager.only = lambda *fields: manager
        manager.first = lambda: profile
        review = {'template': {'reviewTypeCode': 'mcm'}, 'signatures': {'advisor': {'signed': False}}}
        mcm = types.ModuleType('coach_api.mcm_monthly_log')
        mcm.reporting_month = lambda value: str(value)[:7] if value else None
        scope = {
            '__name__': 'coach_api.views', '__package__': 'coach_api',
            'review_application_instance_definitions': SimpleNamespace(review_instance_form_definition=lambda row: dict(review)),
            'REVIEW_TYPE_CODE_MCM': 'mcm',
            'LearnerProfile': SimpleNamespace(objects=manager),
            '_review_learner_identity': lambda learner: {},
            '_review_instance_calendar_record': lambda row: None,
            '_review_instance_meeting_summary_source': lambda row, definition: None,
        }
        functions('coach_api/views.py', scope, {'_coach_review_instance_definition'})
        with patch.dict(sys.modules, {'coach_api.mcm_monthly_log': mcm}), \
                patch.object(coach_api, 'mcm_monthly_log', mcm, create=True):
            definition = scope['_coach_review_instance_definition'](
                {'learner_id': 31, 'target_date': '2026-10-15'})
            self.assertEqual(definition['monthlyLogPreview'], {'learnerId': 17, 'month': '2026-10'})
            profile.enrolment_id = None
            self.assertNotIn('monthlyLogPreview', scope['_coach_review_instance_definition'](
                {'learner_id': 31, 'target_date': '2026-10-15'}))

    def test_failed_monthly_log_copy_stays_visible_and_retryable(self):
        monthly_logs = types.ModuleType('learner_api.monthly_logs')
        monthly_logs.mirror_mcm_coach_signature = Mock(side_effect=ServiceError('Synthetic write failure'))
        monthly_logs.signatures = Mock(return_value=[])
        scope = {'__name__': 'coach_api.mcm_monthly_log', '__package__': 'coach_api',
                 'date': date, 'logger': Mock(), 'FAILURE_MESSAGE': 'Retry the Monthly Log.'}
        functions('coach_api/monthly_activity/application/mcm_monthly_log.py', scope, {'reporting_month', 'sync', 'status'})
        scope['linked_learner'] = Mock(return_value={'id': 17})
        with patch.dict(sys.modules, {'learner_api.monthly_logs': monthly_logs}), \
                patch.object(learner_api, 'monthly_logs', monthly_logs, create=True):
            result = scope['sync'](31, '2026-10-15', 'data:image/png;base64,synthetic', 'Coach')
            self.assertEqual(result['status'], 'failed')
            self.assertEqual(result['month'], '2026-10')
            self.assertEqual(scope['status'](31, '2026-10-15')['status'], 'pending')

    def test_target_month_and_profile_link_are_verified_before_copy(self):
        profile = SimpleNamespace(id=31, enrolment_id=17)
        manager = SimpleNamespace()
        manager.using = lambda alias: manager
        manager.filter = lambda **kwargs: manager
        manager.only = lambda *fields: manager
        manager.first = lambda: profile
        canonical = types.ModuleType('learner_api.canonical_learning')
        canonical.require_profile = Mock(return_value={'id': 31, 'aptem_id': None})
        scope = {'__name__': 'coach_api.mcm_monthly_log', '__package__': 'coach_api',
                 'LearnerProfile': SimpleNamespace(objects=manager), 'date': date}
        functions('coach_api/monthly_activity/application/mcm_monthly_log.py', scope, {'reporting_month', 'linked_learner'})
        self.assertEqual(scope['reporting_month']('2026-10-15'), '2026-10')
        self.assertIsNone(scope['reporting_month']('invalid'))
        with patch.dict(sys.modules, {'learner_api.canonical_learning': canonical}), \
                patch.object(learner_api, 'canonical_learning', canonical, create=True):
            owner = scope['linked_learner'](31)
            self.assertEqual((owner['id'], owner['_profile']['id']), (17, 31))
            canonical.require_profile.assert_called_with(17)
            canonical.require_profile.return_value = {'id': 99}
            with self.assertRaises(ValueError):
                scope['linked_learner'](31)

    def test_coach_mark_is_copied_once_to_its_month_and_existing_mark_is_kept(self):
        from learner_api.monthly_programme_scope import signature_scope_sql
        calls = []
        existing = False
        def query(sql, params):
            nonlocal existing
            calls.append((sql, params))
            if 'SELECT id FROM enrolment."Created_users"' in sql:
                return [{'id': 17}]
            if 'SELECT id FROM "Learner".learner_monthly_signatures' in sql:
                return [{'id': 9}] if existing else []
            if 'INSERT INTO "Learner".learner_monthly_signatures' in sql:
                existing = True
                return [{'id': 9}]
            raise AssertionError(sql)

        locked = Mock()
        scope = {
            'signature_scope_sql': signature_scope_sql,
            'valid_month_key': lambda month: None,
            'old': SimpleNamespace(ServiceError=ServiceError, digest=lambda rows: 'digest'),
            'old_repo': SimpleNamespace(query=query, CUTOFF='2026-08'),
            'canonical': SimpleNamespace(enabled=lambda learner_id: True, profile=lambda learner_id: {'id': 31}),
            'detail_data': lambda *args, **kwargs: {
                'source': 'lms', 'rows': [{'id': 1}], 'profile': {}, 'snapshot_digest': 'reviewed-digest'},
            '_canonical_signature_scope': lambda learner, owner: (31, 'programme'),
            'transaction': SimpleNamespace(atomic=lambda **kwargs: nullcontext()),
            'lock_if_fully_signed': locked, 'json': json,
            '__package__': 'learner_api',
            'connections': {'enrolment': SimpleNamespace(vendor='sqlite')},
        }
        functions('learner_api/monthly_logs.py', scope, {'_mirror_mcm_signature', '_mirror_mcm_signature_locked'})
        actuals = types.ModuleType('learner_api.monthly_actual_cache')
        actuals.require_actuals_for_signing = Mock()
        self.enterContext(patch.dict(sys.modules, {'learner_api.monthly_actual_cache': actuals}))
        learner = {'id': 17, 'name': 'Synthetic learner', 'aptem_id': None}
        mark = 'data:image/png;base64,synthetic'
        result = scope['_mirror_mcm_signature'](learner, '2026-10', mark, 'Synthetic coach', 'coach')
        self.assertEqual(result['status'], 'synced')
        insert = next((sql, values) for sql, values in calls if 'INSERT INTO "Learner".learner_monthly_signatures' in sql)
        self.assertEqual(insert[1][2:5], ['coach', 'Synthetic coach', mark])
        self.assertEqual(json.loads(insert[1][5])['rows'], [{'id': 1}])
        locked.assert_called_once_with(17, '2026-10')

        result = scope['_mirror_mcm_signature'](learner, '2026-10', 'data:image/png;base64,different', 'Other', 'coach')
        self.assertEqual(result['status'], 'already-synced')
        self.assertEqual(sum('INSERT INTO "Learner".learner_monthly_signatures' in sql for sql, _ in calls), 1)

    def test_native_sign_and_retry_use_the_saved_coach_mark(self):
        mcm = types.ModuleType('coach_api.mcm_monthly_log')
        mcm.sync = Mock(return_value={'status': 'synced', 'month': '2026-10'})
        saved = {'signed': True, 'signature': 'data:image/png;base64,saved', 'signedName': 'Synthetic coach'}
        definition = {'template': {'reviewTypeCode': 'mcm'}, 'signatures': {'advisor': saved}}
        recorded = Mock(return_value={'signatures': {'advisor': saved}})
        payload = {'role': 'advisor', 'signedName': 'Synthetic coach', 'signature': saved['signature']}
        scope = {
            '__name__': 'coach_api.views', '__package__': 'coach_api',
            '_authorized_review_instance': lambda request, instance_id: ({'id': instance_id, 'learner_id': 31,
                'target_date': '2026-10-15'}, None),
            'clean_text': lambda value: str(value or '').strip(),
            'parse_json_body': lambda request: payload,
            'authenticated_coach_email': lambda request: 'coach@example.test',
            '_coach_review_instance_definition': lambda row: dict(definition),
            'review_application_instance_signatures': SimpleNamespace(record_review_instance_signature=recorded),
            'review_infrastructure_instance_rows': SimpleNamespace(get_review_instance=lambda ident: {'id': ident, 'learner_id': 31, 'target_date': '2026-10-15'}),
            'JsonResponse': lambda value, status=200: {'body': value, 'status': status},
            'REVIEW_TYPE_CODE_MCM': 'mcm',
        }
        functions('coach_api/views.py', scope, {'coach_review_instance_signature'})
        with patch.dict(sys.modules, {'coach_api.mcm_monthly_log': mcm}), \
                patch.object(coach_api, 'mcm_monthly_log', mcm, create=True):
            response = scope['coach_review_instance_signature'](SimpleNamespace(method='POST'), 'REVI-1')
            self.assertEqual(response['body']['coachMonthlyLog']['status'], 'synced')
            mcm.sync.assert_called_with(31, '2026-10-15', saved['signature'], saved['signedName'])
            self.assertEqual(recorded.call_count, 1)

            payload = {'role': 'advisor', 'retryMonthlyLogSignature': True}
            response = scope['coach_review_instance_signature'](SimpleNamespace(method='POST'), 'REVI-1')
            self.assertEqual(response['body']['coachMonthlyLog']['status'], 'synced')
            self.assertEqual(recorded.call_count, 1)
            mcm.sync.assert_called_with(31, '2026-10-15', saved['signature'], saved['signedName'])

    def test_migrated_sign_and_retry_use_the_saved_coach_mark(self):
        mcm = types.ModuleType('coach_api.mcm_monthly_log')
        mcm.sync = Mock(return_value={'status': 'synced', 'month': '2026-10'})
        saved = SimpleNamespace(signature='data:image/png;base64,saved', signer_name='Synthetic coach')
        overlay = SimpleNamespace(learner_id=31, migrated_signatures=SimpleNamespace(
            filter=lambda **kwargs: SimpleNamespace(first=lambda: saved)))
        definition = {'template': {'reviewTypeCode': 'aptem_mcm'}, 'instance': {'targetDate': '2026-10-15'}}
        payload = {'signature': saved.signature, 'reviewRevision': 1}
        sign = Mock()
        check_revision = Mock()
        views = types.ModuleType('coach_api.views')
        views._imported_review_definition = lambda owner, review_id: dict(definition)
        scope = {
            '__name__': 'coach_api.migrated_completion_views', '__package__': 'coach_api',
            '_coach_review': lambda request, review_id: ('coach@example.test', definition),
            '_payload': lambda request: payload,
            '_locked_overlay': lambda owner, definition, **kwargs: overlay,
            'check_revision': check_revision, '_sign_and_complete': sign,
            'transaction': SimpleNamespace(atomic=lambda: nullcontext()),
            'JsonResponse': lambda value, status=200: {'body': value, 'status': status},
            '_response': lambda owner, review_id: {'body': definition, 'status': 200},
        }
        functions('coach_api/completion/api/migrated_completion_views.py', scope, {'migrated_review_coach_sign'})
        request = SimpleNamespace(login_account=SimpleNamespace(role='staff', email='coach@example.test', pk=4))
        with patch.dict(sys.modules, {'coach_api.mcm_monthly_log': mcm, 'coach_api.views': views,
                                      'coach_api.reviews.application.definitions': views}), \
                patch.object(coach_api, 'mcm_monthly_log', mcm, create=True), \
                patch.object(coach_api, 'views', views, create=True):
            response = scope['migrated_review_coach_sign'](request, 'imported-review:1')
            self.assertEqual(response['body']['coachMonthlyLog']['status'], 'synced')
            sign.assert_called_once()
            mcm.sync.assert_called_with(31, '2026-10-15', saved.signature, saved.signer_name)

            payload = {'retryMonthlyLogSignature': True}
            response = scope['migrated_review_coach_sign'](request, 'imported-review:1')
            self.assertEqual(response['body']['coachMonthlyLog']['status'], 'synced')
            sign.assert_called_once()
            check_revision.assert_called_once()


if __name__ == '__main__':
    unittest.main()
