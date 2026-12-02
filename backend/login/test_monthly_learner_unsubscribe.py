"""No database or live webhook is used by these public endpoint tests."""

import json
from unittest.mock import Mock, patch

import httpx
from django.test import RequestFactory, SimpleTestCase

from login.monthly_learner_unsubscribe import WEBHOOK_URL, confirm
from system_audit.pages import excluded


TOKEN = "a" * 64
PATH = "/login_api/public/monthly-learner-resources/unsubscribe/"


class MonthlyLearnerUnsubscribeTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_public_page_is_excluded_from_server_audit(self):
        self.assertTrue(excluded('/unsubscribe/monthly-learner-resources'))
        self.assertFalse(excluded('/coach/caseload'))

    def post(self, token=TOKEN, **kwargs):
        return self.factory.post(
            PATH, data=json.dumps({"token": token}), content_type="application/json",
            HTTP_X_REQUESTED_WITH="XMLHttpRequest", **kwargs,
        )

    @patch("login.monthly_learner_unsubscribe.httpx.post")
    def test_opening_or_invalid_token_never_calls_webhook(self, upstream):
        self.assertEqual(confirm(self.factory.get(PATH)).status_code, 405)
        response = confirm(self.post("bad-token"))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(json.loads(response.content), {"status": "invalid"})
        upstream.assert_not_called()

    @patch("login.monthly_learner_unsubscribe.httpx.post")
    def test_confirm_posts_only_token_as_json(self, upstream):
        upstream.return_value = Mock(status_code=200)
        response = confirm(self.post())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content), {"status": "success"})
        self.assertIn("no-store", response["Cache-Control"])
        self.assertEqual(response["Referrer-Policy"], "no-referrer")
        upstream.assert_called_once_with(
            WEBHOOK_URL, json={"token": TOKEN}, timeout=10.0, follow_redirects=False,
        )

    @patch("login.monthly_learner_unsubscribe.httpx.post")
    def test_invalid_upstream_token_is_not_success(self, upstream):
        upstream.return_value = Mock(status_code=400)
        response = confirm(self.post())
        self.assertEqual(response.status_code, 400)
        self.assertEqual(json.loads(response.content), {"status": "invalid"})

    @patch("login.monthly_learner_unsubscribe.httpx.post")
    def test_upstream_failure_is_visible_and_not_success(self, upstream):
        upstream.return_value = Mock(status_code=503)
        response = confirm(self.post())
        self.assertEqual(response.status_code, 502)
        self.assertEqual(json.loads(response.content), {"status": "error"})

    @patch("login.monthly_learner_unsubscribe.httpx.post")
    def test_network_failure_is_visible_and_not_success(self, upstream):
        upstream.side_effect = httpx.ConnectError("unavailable", request=httpx.Request("POST", WEBHOOK_URL))
        response = confirm(self.post())
        self.assertEqual(response.status_code, 502)
        self.assertEqual(json.loads(response.content), {"status": "error"})

    @patch("login.monthly_learner_unsubscribe.httpx.post")
    def test_cross_site_form_shape_is_rejected(self, upstream):
        request = self.factory.post(PATH, data={"token": TOKEN})
        self.assertEqual(confirm(request).status_code, 403)
        upstream.assert_not_called()
