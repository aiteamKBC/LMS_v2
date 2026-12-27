"""Request limits (improvement plan REL-6) without a database or network."""
from types import SimpleNamespace
from unittest.mock import patch

from django.core.cache import cache
from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase, override_settings

from config import request_throttle
from config.request_throttle import RequestThrottleMiddleware, over_limit, rule_for
from login import security

LOCMEM = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "rt-tests"}}


@override_settings(CACHES=LOCMEM)
class RequestThrottleMiddlewareTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.factory = RequestFactory()
        self.middleware = RequestThrottleMiddleware(lambda request: HttpResponse("ok"))

    def _get(self, path, account_id=7):
        request = self.factory.get(path)
        request.login_account = SimpleNamespace(id=account_id) if account_id else None
        return self.middleware(request)

    def test_rules_match_only_their_method_and_paths(self):
        self.assertEqual(rule_for("GET", "/learner_api/training-plan-dashboard/commercial/5/"), "heavy_read")
        self.assertEqual(rule_for("GET", "/coach_api/coach/dashboard/summary"), "heavy_read")
        self.assertEqual(rule_for("POST", "/learner_api/reflection/proofread/"), "ai")
        # The submission wizard's rule checks are not AI and are called often
        self.assertIsNone(rule_for("POST", "/learner_api/reflection/assignment/check/"))
        self.assertEqual(rule_for("POST", "/learner_api/reflection/assignment/ai-check/"), "ai")
        self.assertIsNone(rule_for("POST", "/learner_api/training-plan-dashboard/commercial/5/"))
        self.assertIsNone(rule_for("GET", "/learner_api/reflection/proofread/"))
        self.assertIsNone(rule_for("GET", "/login_api/me/"))

    @override_settings(REQUEST_THROTTLE_MODE="enforce")
    def test_enforce_answers_429_after_the_limit_per_account(self):
        limit = request_throttle.RULES["heavy_read"][0]
        path = "/learner_api/training-plan-dashboard/commercial/5/"
        with patch("config.request_throttle.time.time", return_value=1_000_000.0):
            for _ in range(limit):
                self.assertEqual(self._get(path).status_code, 200)
            blocked = self._get(path)
            other_person = self._get(path, account_id=8)
        self.assertEqual(blocked.status_code, 429)
        self.assertEqual(blocked["Retry-After"], "20")
        self.assertEqual(other_person.status_code, 200)

    @override_settings(REQUEST_THROTTLE_MODE="log")
    def test_log_mode_never_blocks_but_logs(self):
        limit = request_throttle.RULES["heavy_read"][0]
        path = "/coach_api/coach/dashboard/learners"
        with self.assertLogs("request_throttle", level="WARNING") as logs:
            for _ in range(limit + 3):
                self.assertEqual(self._get(path).status_code, 200)
        self.assertIn("would block", logs.output[0])

    @override_settings(REQUEST_THROTTLE_MODE="off")
    def test_off_mode_does_not_count(self):
        path = "/coach_api/coach/dashboard/learners"
        for _ in range(request_throttle.RULES["heavy_read"][0] + 3):
            self.assertEqual(self._get(path).status_code, 200)
        self.assertEqual(cache.get(f"rt:heavy_read:a7:{int(1_000_000 // 60)}"), None)

    @override_settings(REQUEST_THROTTLE_MODE="enforce")
    def test_cache_outage_lets_requests_through(self):
        with patch("config.request_throttle.cache.add", side_effect=ConnectionError("valkey down")):
            self.assertEqual(over_limit("ai", "a1"), 0)

    @override_settings(REQUEST_THROTTLE_MODE="bogus")
    def test_unknown_mode_falls_back_to_log(self):
        self.assertEqual(request_throttle.mode(), "log")


class ClientIpTests(SimpleTestCase):
    def _request(self, forwarded):
        return RequestFactory().get("/", HTTP_X_FORWARDED_FOR=forwarded, REMOTE_ADDR="10.20.1.5")

    @override_settings(TRUST_PROXY_IP_HEADER=True, TRUSTED_PROXY_HOPS=2)
    def test_client_forged_entries_are_ignored_behind_cloudfront_and_alb(self):
        # viewer sent "6.6.6.6"; CloudFront appended the viewer, the ALB the edge
        request = self._request("6.6.6.6, 81.2.69.160, 130.176.1.10")
        self.assertEqual(security.client_ip(request), "81.2.69.160")

    @override_settings(TRUST_PROXY_IP_HEADER=True, TRUSTED_PROXY_HOPS=2)
    def test_plain_chain_behind_cloudfront_and_alb(self):
        self.assertEqual(security.client_ip(self._request("81.2.69.160, 130.176.1.10")), "81.2.69.160")

    @override_settings(TRUST_PROXY_IP_HEADER=True, TRUSTED_PROXY_HOPS=0)
    def test_zero_hops_keeps_the_leftmost_entry(self):
        self.assertEqual(security.client_ip(self._request("81.2.69.160, 130.176.1.10")), "81.2.69.160")

    @override_settings(TRUST_PROXY_IP_HEADER=False, TRUSTED_PROXY_HOPS=2)
    def test_header_ignored_unless_trusted(self):
        self.assertEqual(security.client_ip(self._request("81.2.69.160, 130.176.1.10")), "10.20.1.5")


class SignInIpLimitTests(SimpleTestCase):
    @override_settings(REQUEST_THROTTLE_MODE="enforce")
    def test_many_accounts_from_one_ip_is_refused(self):
        with patch.object(security, "failed_accounts_from_ip", return_value=security.THROTTLE_MAX_ACCOUNTS_PER_IP):
            self.assertTrue(security.ip_is_throttled("81.2.69.160"))

    @override_settings(REQUEST_THROTTLE_MODE="enforce")
    def test_a_few_colleagues_mistyping_is_fine(self):
        with patch.object(security, "failed_accounts_from_ip", return_value=3):
            self.assertFalse(security.ip_is_throttled("81.2.69.160"))

    @override_settings(REQUEST_THROTTLE_MODE="enforce", LOGIN_THROTTLE_EXEMPT_IPS=["81.2.69.0/24"])
    def test_exempt_network_is_never_refused(self):
        with patch.object(security, "failed_accounts_from_ip", side_effect=AssertionError("not counted")):
            self.assertFalse(security.ip_is_throttled("81.2.69.160"))

    @override_settings(REQUEST_THROTTLE_MODE="log")
    def test_log_mode_only_logs(self):
        with patch.object(security, "failed_accounts_from_ip", return_value=99), \
                self.assertLogs("request_throttle", level="WARNING"):
            self.assertFalse(security.ip_is_throttled("81.2.69.160"))

    @override_settings(REQUEST_THROTTLE_MODE="enforce")
    def test_reset_requests_per_ip(self):
        with patch.object(security, "recent_failure_count", return_value=security.THROTTLE_MAX_RESETS_PER_IP):
            self.assertTrue(security.reset_ip_exhausted("81.2.69.160"))
        with patch.object(security, "recent_failure_count", return_value=2):
            self.assertFalse(security.reset_ip_exhausted("81.2.69.160"))
