"""Actual provider adapter; transport always mocked, no real credentials."""
import os
import unittest
from unittest.mock import Mock, patch
from curriculum_api.catalogue.infrastructure import calendarific_provider as provider
from curriculum_api.catalogue.tests.test_international_holidays_standalone import body


class ProviderTransport(unittest.TestCase):
    def setUp(self):
        p=patch.dict(os.environ,{'CALENDARIFIC_API_KEY':'synthetic-secret'});p.start();self.addCleanup(p.stop)

    def test_exact_request_contract(self):
        with patch.object(provider.requests,'get',return_value=Mock(status_code=200,json=lambda:body())) as get:
            self.assertEqual(len(provider.fetch_holidays('SA',2030)),1)
            get.assert_called_once_with('https://calendarific.com/api/v2/holidays',params={'api_key':'synthetic-secret','country':'SA','year':2030,'type':'national'},timeout=20)

    def test_timeout_http_and_invalid_json_are_safe(self):
        for result in (provider.requests.Timeout('synthetic-secret in URL'),Mock(status_code=403),Mock(status_code=200,json=Mock(side_effect=ValueError('synthetic-secret')))):
            with self.subTest(result=type(result).__name__),patch.object(provider.requests,'get',side_effect=result if isinstance(result,Exception) else None,return_value=result):
                with self.assertRaises(provider.CalendarUnavailable) as error:provider.fetch_holidays('SA',2030)
                self.assertNotIn('synthetic-secret',str(error.exception))

    def test_malformed_response_maps_to_existing_error(self):
        with patch.object(provider.requests,'get',return_value=Mock(status_code=200,json=lambda:{'meta':None})):
            with self.assertRaises(provider.CalendarUnavailable):provider.fetch_holidays('SA',2030)

    def test_missing_key_never_calls_transport(self):
        with patch.dict(os.environ,{'CALENDARIFIC_API_KEY':''}),patch.object(provider.requests,'get') as get:
            with self.assertRaises(provider.CalendarUnavailable):provider.fetch_holidays('SA',2030)
            get.assert_not_called()

    def test_replacement_authority_is_blocked_without_provider_contract(self):
        with patch.object(provider.requests,'get') as get:
            with self.assertRaisesRegex(provider.CalendarUnavailable,'blocked pending verified'):
                provider.fetch_holidays('SA',2030,require_complete=True)
            get.assert_not_called()
