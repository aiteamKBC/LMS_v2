"""Hermetic service-boundary checks; no project setup, DB, mail or Teams."""

import hashlib
import json
import unittest
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from django.conf import settings
from django.core import signing

if not settings.configured:
    settings.configure(
        SECRET_KEY="isolated-inventory-tests",
        USE_TZ=True,
        DEFAULT_CHARSET="utf-8",
        CACHES={
            "default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}
        },
    )

from django.test import RequestFactory

from .contract import SALT, ExportConfig, ExportError, changes, decode_cursor, snapshot
from .middleware import ServiceRequestIsolation
from .views import export

TOKEN = "synthetic-service-token-for-isolated-tests-only"
CONFIG = ExportConfig(
    "test-source",
    hashlib.sha256(TOKEN.encode()).hexdigest(),
    ("m1", "m2", "m3"),
    datetime.now(UTC) + timedelta(days=1),
)


def items(*identifiers):
    return [
        {
            "external_id": key,
            "entity_type": "module",
            "revision": "r1",
            "op": "upsert",
            "payload": {"title": key},
        }
        for key in identifiers
    ]


class InventoryContractTests(unittest.TestCase):
    def test_authentication_is_explicit_and_expires(self):
        CONFIG.authenticate("Bearer " + TOKEN)
        for header in ("", "Bearer x", "Basic " + TOKEN, "Bearer " + TOKEN + "other"):
            with (
                self.subTest(header=header[:8]),
                self.assertRaises(ExportError) as error,
            ):
                CONFIG.authenticate(header)
            self.assertEqual(error.exception.status, 401)
        with self.assertRaises(ExportError):
            CONFIG.authenticate("Bearer " + TOKEN, now=CONFIG.expires_at)

    def test_disabled_or_unbounded_configuration_fails_closed(self):
        with self.assertRaises(ExportError):
            ExportConfig.from_env({})
        env = {
            "EVIDRISE_EXPORT_ENABLED": "1",
            "EVIDRISE_EXPORT_SOURCE_ID": CONFIG.source_id,
            "EVIDRISE_EXPORT_TOKEN_SHA256": CONFIG.token_hash,
            "EVIDRISE_EXPORT_MODULE_IDS": "m1,m2",
            "EVIDRISE_EXPORT_EXPIRES_AT": CONFIG.expires_at.isoformat(),
        }
        self.assertEqual(ExportConfig.from_env(env).modules, ("m1", "m2"))
        for value in ("", ",".join("m" + str(i) for i in range(11)), "a/b"):
            with self.subTest(value=value), self.assertRaises(ExportError):
                ExportConfig.from_env({**env, "EVIDRISE_EXPORT_MODULE_IDS": value})

    def test_complete_empty_snapshot_has_checkpoint(self):
        page = snapshot(CONFIG, [], 100)
        self.assertTrue(page["complete"])
        self.assertIsNone(page["next_cursor"])
        self.assertEqual(changes(CONFIG, [], page["changes_cursor"])["items"], [])

    def test_pagination_only_issues_checkpoint_after_last_page(self):
        data = items("m1", "m2", "m3")
        page = snapshot(CONFIG, data, 1)
        identity, as_of = page["snapshot_id"], page["source_as_of"]
        received = []
        while True:
            received += [x["external_id"] for x in page["items"]]
            self.assertEqual(
                (page["snapshot_id"], page["source_as_of"]), (identity, as_of)
            )
            if page["complete"]:
                self.assertTrue(page["changes_cursor"])
                break
            self.assertIsNone(page["changes_cursor"])
            page = snapshot(CONFIG, data, 1, page["next_cursor"])
        self.assertEqual(received, ["m1", "m2", "m3"])

    def test_edit_during_snapshot_requires_restart(self):
        data = items("m1", "m2")
        first = snapshot(CONFIG, data, 1)
        data[1]["revision"] = "r2"
        with self.assertRaises(ExportError) as error:
            snapshot(CONFIG, data, 1, first["next_cursor"])
        self.assertEqual(
            (error.exception.status, error.exception.code), (409, "snapshot_changed")
        )

    def test_cursor_cannot_cross_source_allowlist_or_credential(self):
        cursor = snapshot(CONFIG, items("m1", "m2"), 1)["next_cursor"]
        for config in (
            replace(CONFIG, source_id="another"),
            replace(CONFIG, modules=("m1",)),
            replace(CONFIG, token_hash="b" * 64),
        ):
            with self.subTest(config=config.source_id), self.assertRaises(ExportError):
                decode_cursor(config, cursor, "snapshot")
        with self.assertRaises(ExportError):
            decode_cursor(CONFIG, cursor, "changes")
        with self.assertRaises(ExportError):
            decode_cursor(CONFIG, "https://other.test/" + cursor, "snapshot")

    def test_expired_cursor_requires_bootstrap(self):
        cursor = snapshot(CONFIG, items("m1", "m2"), 1)["next_cursor"]
        with (
            patch(
                "django.core.signing.time.time",
                return_value=datetime.now().timestamp() + 1000,
            ),
            self.assertRaises(ExportError) as error,
        ):
            decode_cursor(CONFIG, cursor, "snapshot")
        self.assertEqual(error.exception.status, 410)

    def test_bearer_credential_cannot_forge_a_server_checkpoint(self):
        cursor = snapshot(CONFIG, items("m1", "m2"), 1)["next_cursor"]
        payload = signing.loads(cursor, salt=SALT)
        payload["after"] = "m3"
        # The caller can derive its token hash; that must not be the signing key.
        forged = signing.dumps(payload, key=CONFIG.token_hash, salt=SALT, compress=True)
        with self.assertRaises(ExportError):
            decode_cursor(CONFIG, forged, "snapshot")

    def test_delta_is_idempotent_and_hard_removal_is_explicit(self):
        data = items("m1", "m2")
        cursor = snapshot(CONFIG, data, 100)["changes_cursor"]
        self.assertEqual(changes(CONFIG, data, cursor)["items"], [])
        data = items("m1")
        data[0]["revision"] = "r2"
        result = changes(CONFIG, data, cursor)
        self.assertEqual(
            [(x["external_id"], x["op"]) for x in result["items"]],
            [("m1", "upsert"), ("m2", "delete")],
        )
        self.assertEqual(changes(CONFIG, data, result["changes_cursor"])["items"], [])


class ServiceBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.config = patch(
            "content_export.views.ExportConfig.from_env", return_value=CONFIG
        ).start()
        self.database = patch(
            "content_export.views.selectors.inventory", return_value=items("m1")
        ).start()
        self.limiter = patch(
            "content_export.views.cache.add", return_value=True
        ).start()
        self.addCleanup(patch.stopall)

    def request(self, operation="capabilities", query="", token=TOKEN, method="get"):
        request = getattr(self.factory, method)(
            "/login_api/content-export/v1/" + operation + query,
            HTTP_AUTHORIZATION="Bearer " + token,
        )
        return export(request, operation)

    def test_session_or_staff_without_service_token_has_no_access(self):
        request = self.factory.get("/")
        request.login_account = {"role": "admin"}
        self.assertEqual(export(request, "capabilities").status_code, 401)
        self.database.assert_not_called()

    def test_capabilities_are_honest_and_private(self):
        result = self.request()
        body = json.loads(result.content)
        self.assertTrue(body["capabilities"]["content"])
        self.assertTrue(body["capabilities"]["media"])
        self.assertTrue(body["capabilities"]["quizzes"])
        self.assertFalse(body["capabilities"]["legacy"])
        self.assertIn("no-store", result["Cache-Control"])
        self.assertEqual(result["Vary"], "Authorization")
        self.database.assert_not_called()

    def test_read_api_rejects_writes_and_scope_overrides_before_database(self):
        for method, query in (
            ("post", ""),
            ("put", ""),
            ("delete", ""),
            ("get", "?module_id=outside"),
            ("get", "?page_size=1&page_size=2"),
            ("get", "?page_size=101"),
            ("get", "?cursor=forged"),
        ):
            with self.subTest(method=method, query=query):
                self.assertGreaterEqual(
                    self.request("snapshot", query, method=method).status_code, 400
                )
        self.database.assert_not_called()

    def test_rate_limit_and_cache_failure_fail_closed(self):
        self.limiter.return_value = False
        result = self.request("snapshot")
        self.assertEqual(result.status_code, 429)
        self.assertIn("Retry-After", result)
        self.limiter.side_effect = ConnectionError("private cache details")
        result = self.request("snapshot")
        self.assertEqual(result.status_code, 503)
        self.assertNotIn(b"private cache", result.content)
        self.database.assert_not_called()

    def test_database_error_does_not_leak_query_or_credentials(self):
        import psycopg

        self.database.side_effect = psycopg.OperationalError("private source details")
        result = self.request("snapshot")
        self.assertEqual(result.status_code, 503)
        self.assertNotIn(b"private", result.content)

    def test_service_request_discards_browser_identity_before_session_middleware(self):
        request = self.factory.get(
            "/login_api/content-export/v1/snapshot",
            HTTP_COOKIE="kbc_session=private; sessionid=private",
        )
        middleware = ServiceRequestIsolation(lambda request: request)
        self.assertEqual(middleware(request).COOKIES, {})
        self.assertNotIn("HTTP_COOKIE", request.META)
        request = self.factory.get("/learner_api/home/", HTTP_COOKIE="kbc_session=keep")
        self.assertEqual(middleware(request).COOKIES["kbc_session"], "keep")


if __name__ == "__main__":
    unittest.main()
