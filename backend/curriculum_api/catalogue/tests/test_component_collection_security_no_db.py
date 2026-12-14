"""Collection read authorization stays outside cached/selected responses."""
import os
from types import SimpleNamespace
from unittest.mock import Mock, patch
from django.http import JsonResponse
from django.test import RequestFactory, SimpleTestCase
from login.api_gate import ApiSessionGateMiddleware
from curriculum_api.catalogue.infrastructure.component_collection import collection_options


class ComponentReadSecurity(SimpleTestCase):
    def test_anonymous_learner_employer_cannot_reach_cached_or_paged_reads(self):
        for account, status in ((None,401),(SimpleNamespace(role='learner'),403),(SimpleNamespace(role='employer'),403)):
            for query in ({'fields':'programme'}, {'page':'1'}, {}):
                with self.subTest(role=getattr(account,'role',None),query=query):
                    handler = Mock(return_value=JsonResponse({}))
                    request = RequestFactory().get('/curriculum_api/curriculum/components/',query)
                    with patch.dict(os.environ, {'API_REQUIRE_AUTH':'1'}), patch('login.api_gate.authenticate_request',return_value=account):
                        response = ApiSessionGateMiddleware(handler)(request)
                    self.assertEqual(response.status_code,status)
                    handler.assert_not_called()

    def test_staff_can_reach_the_same_collection_contract(self):
        handler = Mock(return_value=JsonResponse({'results':[]}))
        with patch.dict(os.environ, {'API_REQUIRE_AUTH':'1'}), patch('login.api_gate.authenticate_request',return_value=SimpleNamespace(role='staff')):
            response = ApiSessionGateMiddleware(handler)(RequestFactory().get('/curriculum_api/curriculum/components/',{'page':'1'}))
        self.assertEqual(response.status_code,200)
        handler.assert_called_once()

    def test_page_parameters_are_bounded_and_module_ids_remain_values(self):
        options = collection_options(RequestFactory().get('/x',{'page':'-8','page_size':'999999','module_catalogue_ids':"M'); DROP TABLE x;--"}))
        self.assertEqual(options[1:3],(1,250))
        self.assertEqual(options[0],["M'); DROP TABLE x;--"])
