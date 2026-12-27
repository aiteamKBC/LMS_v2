"""Run the actual health view with synthetic dependencies; no Django setup or DB."""
import ast
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock


class DatabaseFailure(Exception):
    pass


class Response(dict):
    def __init__(self, payload):
        super().__init__()
        self.payload = payload
        self.status_code = 200


class HealthContractTests(unittest.TestCase):
    def setUp(self):
        source = (Path(__file__).parent / 'views.py').read_text(encoding='utf-8-sig')
        node = next(n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef) and n.name == 'health')
        node.decorator_list = []
        self.objects = MagicMock()
        self.objects.count.return_value = 12
        self.objects.exclude.return_value.count.return_value = 9
        configuration = SimpleNamespace(is_configured=lambda: False, missing_settings=lambda: ['SETTING_NAME'])
        namespace = {'LoginAccount': SimpleNamespace(objects=self.objects), 'DatabaseError': DatabaseFailure,
                     'JsonResponse': Response, 'email_azure': configuration, 'microsoft_sso': configuration}
        exec(compile(ast.Module(body=[node], type_ignores=[]), 'health-view', 'exec'), namespace)
        self.health = namespace['health']

    def test_existing_login_configuration_and_database_contract_remain_available(self):
        response = self.health(None)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.payload, {
            'ok': True, 'database': {'ok': True, 'error': None, 'accounts': 12, 'accountsWithPassword': 9},
            'email': {'configured': False, 'missing': ['SETTING_NAME']},
            'microsoftSso': {'configured': False, 'missing': ['SETTING_NAME']}})
        self.assertEqual(response['Cache-Control'], 'no-store')

    def test_database_failures_are_visible_without_leaking_internal_details(self):
        for failing_query in (self.objects.count, self.objects.exclude.return_value.count):
            with self.subTest(query=failing_query):
                failing_query.side_effect = DatabaseFailure('SELECT private_table host=db.internal password=synthetic-secret')
                response = self.health(None)
                failing_query.side_effect = None
                self.assertFalse(response.payload['ok'])
                self.assertEqual(response.payload['database'], {
                    'ok': False, 'error': 'Database temporarily unavailable.',
                    'accounts': None, 'accountsWithPassword': None})
                for secret in ('SELECT', 'private_table', 'db.internal', 'synthetic-secret'):
                    self.assertNotIn(secret, json.dumps(response.payload))
                self.assertEqual(response['Cache-Control'], 'no-store')
                self.assertIn('microsoftSso', response.payload)

    def test_unrelated_programming_errors_are_not_fabricated_as_readiness(self):
        self.objects.count.side_effect = ValueError('bug')
        with self.assertRaises(ValueError):
            self.health(None)


if __name__ == '__main__':
    unittest.main()
