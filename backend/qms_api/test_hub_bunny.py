"""No real Stream accounts, credentials, files or HTTP requests."""
import io
import os
import unittest
from unittest.mock import Mock, patch
from uuid import UUID

import requests

from qms_api.quality_stream.client import BunnyClient, COLLECTIONS, QUALITY_HUB_LIBRARY_ID, StreamError


NAMES = ["Positive Moments", "Negative Moments", "General Videos", "Live sessions", "Coaching Sessions"]
KEY = "stub-key-for-offline-tests"
BASE = "https://video.bunnycdn.com/library/857938/"
VIDEO = UUID(int=83)
TARGET = UUID(int=1)


def rows():
    return [{"videoLibraryId": 857938, "guid": str(UUID(int=i)), "name": name}
            for i, name in enumerate(NAMES, 1)]


def page(items, current=1, total=5):
    return dict(items=items, currentPage=current, totalItems=total, itemsPerPage=100)


def video(**overrides):
    return dict(dict(videoLibraryId=857938, guid=str(VIDEO), collectionId=str(TARGET), status=3),
                **overrides)


def reply(data, code=200):
    result = Mock(status_code=code)
    result.json.return_value = data
    return result


class BunnyClientTests(unittest.TestCase):
    def setUp(self):
        network = patch.object(requests.Session, "send", side_effect=AssertionError("network not allowed"))
        network.start()
        self.addCleanup(network.stop)
        enabled = patch.dict(os.environ, {"QUALITY_HUB_BUNNY_UPLOADS_ENABLED": "true"})
        enabled.start()
        self.addCleanup(enabled.stop)
        self.http = Mock()
        self.client = BunnyClient(857938, KEY, session=self.http)

    def test_readonly_even_if_low_level_transport_is_called(self):
        with patch.dict(os.environ, {}, clear=True):
            for flag in (None, "false", "TRUE", "1"):
                if flag is not None:
                    os.environ["QUALITY_HUB_BUNNY_UPLOADS_ENABLED"] = flag
                with self.assertRaisesRegex(StreamError, "uploads_disabled"):
                    self.client.create(TARGET, "test")
                with self.assertRaisesRegex(StreamError, "uploads_disabled"):
                    self.client.put(VIDEO, io.BytesIO(b"test"))
        self.http.request.assert_not_called()

    def test_preflight_is_get_only(self):
        from qms_api.management.commands.quality_bunny import Command
        from django.test import override_settings
        out = io.StringIO()
        self.http.request.return_value = reply(page(rows()))
        with patch.dict(os.environ, {}, clear=True), override_settings(INTEGRATIONS_TEST_MODE=False), \
             patch.object(BunnyClient, "from_env", return_value=self.client):
            Command(stdout=out).handle(collections=True, schema=False)
        self.assertEqual(self.http.request.call_count, 1)
        self.assertEqual(self.http.request.call_args.args[0], "GET")
        self.assertNotIn(KEY, out.getvalue())
        for name in NAMES:
            self.assertIn(name, out.getvalue())

    def test_uses_only_dedicated_config(self):
        other = {"BUNNY_API_KEY": KEY, "BUNNY_LIBRARY_ID": "27"}
        with patch.dict(os.environ, other, clear=True):
            with self.assertRaises(StreamError):
                BunnyClient.from_env()
            os.environ["QUALITY_HUB_BUNNY_LIBRARY_ID"] = "857938"
            with self.assertRaises(StreamError):
                BunnyClient.from_env()
            os.environ["QUALITY_HUB_BUNNY_API_KEY"] = KEY
            self.assertEqual(QUALITY_HUB_LIBRARY_ID, 857938)
            self.assertEqual(BunnyClient.from_env().library_id, 857938)
            del os.environ["QUALITY_HUB_BUNNY_LIBRARY_ID"]
            client = BunnyClient.from_env()
            self.assertEqual(client.library_id, 857938)
            self.assertNotIn(KEY, repr(client))
            self.assertFalse(client._session.trust_env)
            self.assertEqual(client._session.get_adapter(BASE).max_retries.total, 0)

    def test_rejects_invalid_credentials(self):
        for value in (True, 0, -1, 2**63, 27, 857937, 3.0, "857938"):
            with self.subTest(value=value), self.assertRaises(StreamError):
                BunnyClient(value, KEY)
        for value in ("", "857937", "27", "857938 ", "1/other", "857938.0", "-2", "10\n", "0857938", "9" * 100):
            with patch.dict(os.environ, {"QUALITY_HUB_BUNNY_LIBRARY_ID": value,
                                        "QUALITY_HUB_BUNNY_API_KEY": KEY}, clear=True):
                with self.assertRaises(StreamError):
                    BunnyClient.from_env()
        for key in ("", None, " ", KEY + "\r\nOther: x"):
            with self.assertRaises(StreamError):
                BunnyClient(857938, key)

    def test_complete_ordered_collection_map_across_pages(self):
        items = list(reversed(rows()))
        items.append(dict(items[0], name="Unrelated", guid=str(UUID(int=12))))
        self.http.request.side_effect = [reply(page(items[:2], 1, 6)), reply(page(items[2:], 2, 6))]
        result = self.client.collections()
        codes = ["positive", "negative", "general", "live", "coaching"]
        self.assertEqual(list(result), codes)
        self.assertEqual(list(COLLECTIONS.values()), NAMES)
        self.assertEqual(list(result.values()), [UUID(int=n) for n in range(1, 6)])
        self.assertEqual(self.http.request.call_count, 2)
        for n, call in enumerate(self.http.request.call_args_list, 1):
            self.assertEqual(call.args, ("GET", BASE + "collections"))
            self.assertEqual(call.kwargs["params"], {"page": n, "itemsPerPage": 100})

    def test_missing_ambiguous_foreign_or_malformed_collection(self):
        data = rows()
        for override in (dict(name="positive moments"), dict(name="Positive  Moments"),
                         dict(name="Positive Moments "), dict(name=None), dict(guid=None),
                         dict(guid=data[1]["guid"]), dict(videoLibraryId=28), dict(videoLibraryId="857938"),
                         dict(name="Different")):
            with self.subTest(override=override):
                self.http.request.return_value = reply(page([dict(data[0], **override), *data[1:]]))
                with self.assertRaises(StreamError):
                    self.client.collections()
        self.assertTrue(all(c.args[0] == "GET" for c in self.http.request.call_args_list))

    def test_later_ambiguous_name_or_guid_blocks_results(self):
        for extra in (dict(rows()[0], guid=str(UUID(int=10))),
                      dict(rows()[0], name="positive moments ", guid=str(UUID(int=11))),
                      dict(rows()[0], name="Unexpected")):
            self.http.request.side_effect = [reply(page(rows(), 1, 6)), reply(page([extra], 2, 6))]
            with self.assertRaises(StreamError):
                self.client.collections()

    def test_pagination_fails_closed(self):
        for result in [page([], 1, 1), page(rows(), 2), page(rows(), 1, 3),
                       page("bad"), page([None]), page(rows(), total=True), {}]:
            self.http.request.return_value = reply(result)
            with self.assertRaises(StreamError):
                self.client.collections()
        self.http.request.side_effect = [reply(page(rows(), total=6)), reply(page([], 2, 5))]
        with self.assertRaises(StreamError):
            self.client.collections()

    def test_creation_upload_and_verification(self):
        self.http.request.side_effect = [reply(video(status=0)), reply({"success": True}), reply(video())]
        stream = io.BytesIO(b"synthetic")
        created = self.client.create(TARGET, "Quality Hub test")
        self.assertEqual(created, VIDEO)
        self.client.put(created, stream)
        self.assertEqual(self.client.status(created, TARGET), 3)
        create, put, get = self.http.request.call_args_list
        self.assertEqual(create.args, ("POST", BASE + "videos"))
        self.assertEqual(create.kwargs["json"], {"title": "Quality Hub test", "collectionId": str(TARGET)})
        self.assertEqual(put.args, ("PUT", BASE + "videos/" + str(VIDEO)))
        self.assertIs(put.kwargs["data"], stream)
        self.assertEqual(put.kwargs["headers"]["Content-Type"], "application/octet-stream")
        self.assertEqual(get.args, ("GET", BASE + "videos/" + str(VIDEO)))
        for call in (create, put, get):
            self.assertEqual(call.kwargs["headers"]["AccessKey"], KEY)
            self.assertIs(call.kwargs["allow_redirects"], False)
            self.assertTrue(all(t > 0 for t in call.kwargs["timeout"]))

    def test_verify_remote_identity(self):
        for bad in [video(videoLibraryId=99), video(guid="invalid"), video(collectionId=None),
                    video(collectionId=str(VIDEO)), video(guid=str(UUID(int=0)))]:
            self.http.request.return_value = reply(bad)
            with self.assertRaises(StreamError):
                self.client.create(TARGET, "test")
            with self.assertRaises(StreamError):
                self.client.status(VIDEO, TARGET)
        for bad in [video(guid=str(UUID(int=99))), video(status=True), video(status=None), video(status=-1)]:
            self.http.request.return_value = reply(bad)
            with self.assertRaises(StreamError):
                self.client.status(VIDEO, TARGET)

    def test_put_requires_binary_and_explicit_success(self):
        for invalid in [None, io.StringIO("text"), "path", b"raw"]:
            with self.assertRaises(StreamError):
                self.client.put(VIDEO, invalid)
        self.http.request.assert_not_called()
        for result in [{}, {"success": False}, {"success": 1}, {"success": "true"}]:
            self.http.request.return_value = reply(result)
            with self.assertRaises(StreamError):
                self.client.put(VIDEO, io.BytesIO(b"x"))

    def test_no_guessing_invalid_input(self):
        for bad in ["", None, "x\ny", "  "]:
            with self.assertRaises(StreamError):
                self.client.create(TARGET, bad)
        for bad in [None, UUID(int=0), "../videos", str(VIDEO) + "?x"]:
            with self.assertRaises(StreamError):
                self.client.create(bad, "test")
            with self.assertRaises(StreamError):
                self.client.put(bad, io.BytesIO(b"x"))
            with self.assertRaises(StreamError):
                self.client.status(VIDEO, bad)
        self.http.request.assert_not_called()

    def test_failures_no_retry_no_secret(self):
        invalid = reply(None)
        invalid.json.side_effect = ValueError(KEY)
        for response in [reply(KEY, 302), reply(KEY, 401), reply(KEY, 429), reply(KEY, 500),
                         reply([KEY]), invalid, requests.Timeout(KEY), requests.ConnectionError(KEY)]:
            self.http.request.reset_mock()
            self.http.request.side_effect = [response]
            with self.assertRaises(StreamError) as caught:
                self.client.create(TARGET, "test")
            self.assertNotIn(KEY, repr(caught.exception))
            self.assertIsNone(caught.exception.__context__)
            self.http.request.assert_called_once()


class QualityCommandTests(unittest.TestCase):
    def test_local_check_does_not_contact_bunny_or_expose_the_secret(self):
        from django.core.management import call_command
        output = io.StringIO()
        with patch.dict(os.environ, {'QUALITY_HUB_BUNNY_API_KEY': KEY}, clear=True), \
                patch.object(requests.Session, 'request') as network:
            call_command('quality_bunny', stdout=output)
            network.assert_not_called()
        self.assertIn('857938', output.getvalue())
        self.assertIn('Upload flag off', output.getvalue())
        self.assertNotIn(KEY, output.getvalue())

    def test_missing_key_and_test_environment_fail_closed(self):
        from django.core.management import call_command, CommandError
        from django.test import override_settings
        with patch.dict(os.environ, {}, clear=True), override_settings(INTEGRATIONS_TEST_MODE=True), \
                patch.object(requests.Session, 'request') as network:
            with self.assertRaisesRegex(CommandError, 'invalid_stream_key'):
                call_command('quality_bunny')
            with self.assertRaisesRegex(CommandError, 'disabled'):
                call_command('quality_bunny', '--collections')
            with self.assertRaisesRegex(StreamError, 'external_stream_disabled'):
                BunnyClient(857938, KEY).collections()
            network.assert_not_called()

    def test_missing_schema_refuses_to_write_or_send(self):
        from qms_api.quality_stream.backend import require_stream_schema
        db = Mock()
        db.execute.return_value.fetchone.return_value = (False,)
        with self.assertRaisesRegex(StreamError, 'stream_schema_missing'):
            require_stream_schema(db)
        sql = db.execute.call_args.args[0].lower().strip()
        self.assertTrue(sql.startswith('select'))
        self.assertNotIn('public.', sql)

    def test_read_only_check_never_echoes_transport_response(self):
        from django.core.management import call_command, CommandError
        from django.test import override_settings
        out = io.StringIO()
        with patch.dict(os.environ, {'QUALITY_HUB_BUNNY_API_KEY': KEY}, clear=True), \
                override_settings(INTEGRATIONS_TEST_MODE=False), \
                patch.object(requests.Session, 'request', return_value=reply(KEY, 401)):
            with self.assertRaises(CommandError) as err:
                call_command('quality_bunny', '--collections', stdout=out)
        self.assertNotIn(KEY, str(err.exception)+out.getvalue())

    def test_delivery_denies_test_mode_and_unsafe_connections(self):
        from django.test import override_settings
        from qms_api.quality_stream.backend import delivery_service
        target = 'qms_api.quality_stream.backend'
        with patch(target+'.Connection') as real, patch(target+'.connections') as databases:
            db = databases['default']
            db.vendor = 'postgresql'
            for test, atomic in [(True, False), (False, True)]:
                db.in_atomic_block = atomic
                with override_settings(INTEGRATIONS_TEST_MODE=test), self.assertRaises(StreamError):
                    with delivery_service(authorize=Mock(), open_media=Mock()):
                        self.fail('should have refused')
            real.connect.assert_not_called()
