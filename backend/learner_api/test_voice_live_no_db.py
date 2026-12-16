"""Live listening relayed by the LMS: access, limits, settings. No database, no OpenAI.

OpenAI is a stand-in that records every connection, so each refusal can show
that nothing paid was opened. The shared cache is an in-memory stand-in for
the strict Redis calls the limits use.
"""
import ast
import asyncio
import base64
import json
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest import mock

import aiohttp
from channels.testing import WebsocketCommunicator
from django.test import SimpleTestCase, override_settings

from learner_api import voice_live

ROUTE = "/ws/learner/voice/live/"
APP_HEADERS = [(b"x-requested-with", b"XMLHttpRequest")]
LIVE = dict(
    VOICE_LIVE_ENABLED=True,
    OPENAI_API_KEY="main-key",
    OPENAI_LIVE_API_KEY="",
    OPENAI_LIVE_TRANSCRIPTION_MODEL="gpt-live-transcribe",
    VOICE_LIVE_MAX_SECONDS=15,
    VOICE_LIVE_DAILY_SECONDS=1200,
    VOICE_LIVE_MAX_CONCURRENT=40,
    ALLOWED_HOSTS=["lms.kentbusinesscollege.org"],
)


class SharedCache:
    """The strict shared-cache calls the limits make."""

    def __init__(self):
        self.values = {}

    def __call__(self, name, *args, **kwargs):
        return getattr(self, name)(*args, **kwargs)

    def get(self, key):
        return self.values.get(key)

    def add(self, key, value, timeout=None):
        if key in self.values:
            return False
        self.values[key] = value
        return True

    def delete(self, key):
        self.values.pop(key, None)

    def incr(self, key, delta=1):
        self.values[key] += delta
        return self.values[key]


def text(data):
    return SimpleNamespace(type=aiohttp.WSMsgType.TEXT, data=json.dumps(data))


class Upstream:
    """OpenAI's transcription socket: accepts the session, transcribes a commit."""

    def __init__(self, refuse=False, transcript="Bravo"):
        self.sent, self.closed = [], False
        self.events = asyncio.Queue()
        self.refuse, self.transcript = refuse, transcript

    async def send_json(self, data):
        self.sent.append(data)
        if data["type"] == "session.update":
            await self.events.put(text({"type": "error"} if self.refuse else {"type": "session.updated"}))
        elif data["type"] == "input_audio_buffer.commit":
            await self.events.put(text({"type": voice_live.COMPLETED, "transcript": self.transcript}))

    async def receive(self):
        return await self.events.get()

    async def close(self):
        self.closed = True
        await self.events.put(SimpleNamespace(type=aiohttp.WSMsgType.CLOSED, data=None))

    def kinds(self):
        return [item["type"] for item in self.sent]


class Http:
    def __init__(self):
        self.closed = False

    async def close(self):
        self.closed = True


class OpenAI:
    """Every connection the relay opens, with the key and identifier it used."""

    def __init__(self, **options):
        self.options, self.sockets, self.calls = options, [], []

    async def __call__(self, key, identifier):
        self.calls.append((key, identifier))
        socket = Upstream(**self.options)
        self.sockets.append(socket)
        return Http(), socket


def account(role="learner", pk=7):
    return SimpleNamespace(id=pk, pk=pk, role=role)


def gate(*, who=account(), unreadable=False, refusal=None):
    """Stand-ins for login.sessions and login.api_gate."""
    sessions = ModuleType("login.sessions")
    sessions.authenticate_request = lambda request: who
    sessions.session_unreadable = lambda request: unreadable
    api_gate = ModuleType("login.api_gate")
    api_gate.calls = []

    def refusal_for(path, acct, **kwargs):
        api_gate.calls.append((path, kwargs))
        return refusal

    api_gate.refusal_for = refusal_for
    return mock.patch.dict(sys.modules, {"login.sessions": sessions, "login.api_gate": api_gate}), api_gate


@override_settings(**LIVE)
class LiveTestCase(SimpleTestCase):

    def setUp(self):
        self.cache = SharedCache()
        self.openai = OpenAI()
        self.learner = 7
        patches = [
            mock.patch.object(voice_live, "_shared", self.cache),
            mock.patch.object(voice_live, "open_upstream", self.openai),
            mock.patch.object(voice_live, "authorise", lambda cookies, quiz: self.learner),
            mock.patch.object(voice_live, "_expected_words", lambda value: [w for w in value.split(",") if w]),
        ]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)

    def app(self):
        async def nothing(scope, receive, send):  # the other WebSockets
            raise AssertionError("passed on")

        return voice_live.VoiceLiveASGI(nothing)

    def connection(self, query="quiz=12&expected=Alpha,Bravo", headers=APP_HEADERS):
        return WebsocketCommunicator(self.app(), f"{ROUTE}?{query}", headers=headers)

    async def opened(self, **kwargs):
        client = self.connection(**kwargs)
        connected, _ = await client.connect()
        self.assertTrue(connected)
        self.assertEqual(await client.receive_json_from(), {"type": "ready", "maxSeconds": 15})
        return client

    async def refused_after_accept(self, client, code, reason):
        connected, _ = await client.connect()
        self.assertTrue(connected)
        self.assertEqual(await client.receive_json_from(), {"type": "error", "code": reason})
        self.assertEqual((await client.receive_output())["code"], code)


class HandshakeTests(LiveTestCase):

    async def test_off_by_default_the_route_does_not_answer(self):
        with override_settings(VOICE_LIVE_ENABLED=False):
            with self.assertRaises(AssertionError):
                await self.connection().connect()
        self.assertEqual(self.openai.calls, [])

    async def test_without_a_key_the_socket_is_not_accepted(self):
        with override_settings(OPENAI_API_KEY="", OPENAI_LIVE_API_KEY=""):
            connected, _ = await self.connection().connect()
        self.assertFalse(connected)
        self.assertEqual(self.openai.calls, [])

    async def test_a_browser_cannot_open_it_from_another_site(self):
        connected, _ = await self.connection(headers=[(b"origin", b"https://evil.example")]).connect()
        self.assertFalse(connected)
        connected, _ = await self.connection(
            headers=APP_HEADERS + [(b"origin", b"https://evil.example")]).connect()
        self.assertFalse(connected)
        self.assertEqual(self.openai.calls, [])

    async def test_the_app_header_is_required(self):
        connected, _ = await self.connection(headers=[]).connect()
        self.assertFalse(connected)
        self.assertEqual(self.openai.calls, [])

    async def test_the_lms_own_origin_is_allowed(self):
        client = await self.opened(headers=APP_HEADERS + [(b"origin", b"https://lms.kentbusinesscollege.org")])
        await client.disconnect()

    async def test_a_quiz_is_required(self):
        await self.refused_after_accept(self.connection(query="expected=start"), 4404, "quiz_required")
        await self.refused_after_accept(self.connection(query="quiz=12a"), 4404, "quiz_required")
        self.assertEqual(self.openai.calls, [])

    async def test_a_refused_learner_reaches_no_paid_connection(self):
        def refuse(cookies, quiz):
            raise voice_live.Refused(4403, "learners_only")

        with mock.patch.object(voice_live, "authorise", refuse):
            await self.refused_after_accept(self.connection(), 4403, "learners_only")
        self.assertEqual(self.openai.calls, [])
        self.assertEqual(self.cache.values, {})


class AuthoriseTests(SimpleTestCase):
    """``authorise``: the session, the role, the programme start, the quiz."""

    def run_it(self, **kwargs):
        quiz_exists = kwargs.pop("quiz_exists", True)
        patched, api_gate = gate(**kwargs)
        with patched, mock.patch.object(voice_live, "_quiz_exists", lambda quiz: quiz_exists) as _:
            return voice_live.authorise({"kbc_session": "token"}, 12), api_gate

    def refused(self, **kwargs):
        with self.assertRaises(voice_live.Refused) as caught:
            self.run_it(**kwargs)
        return caught.exception.code, caught.exception.reason

    def test_a_signed_in_learner_with_a_started_programme(self):
        who, api_gate = self.run_it()
        self.assertEqual(who, 7)
        self.assertEqual(api_gate.calls, [("/learner_api/voice/live/", {"method": "POST"})])

    def test_signed_out(self):
        self.assertEqual(self.refused(who=None), (4401, "unauthenticated"))

    def test_an_unreadable_session_is_not_a_sign_out(self):
        self.assertEqual(self.refused(who=None, unreadable=True), (4503, "session_unreadable"))

    def test_only_learners(self):
        for role in ("coach", "staff", "admin", "employer", None):
            with self.subTest(role=role):
                self.assertEqual(self.refused(who=account(role=role)), (4403, "learners_only"))

    def test_the_programme_must_have_started(self):
        not_started = SimpleNamespace(status_code=403)
        self.assertEqual(self.refused(refusal=not_started), (4403, "not_allowed"))
        self.assertEqual(self.refused(refusal=SimpleNamespace(status_code=503)), (4503, "access_unavailable"))

    def test_a_real_quiz(self):
        self.assertEqual(self.refused(quiz_exists=False), (4404, "quiz_not_found"))


class SessionTests(LiveTestCase):

    async def test_audio_in_words_out_then_closed(self):
        client = await self.opened()
        socket = self.openai.sockets[0]
        self.assertEqual(self.openai.calls[0], ("main-key", voice_live.safety_identifier(7)))
        update = socket.sent[0]
        self.assertEqual(update["session"]["audio"]["input"]["transcription"],
                         {"model": "gpt-live-transcribe", "language": "en", "keywords": ["Alpha", "Bravo"]})
        self.assertIsNone(update["session"]["audio"]["input"]["turn_detection"])

        audio = b"\x01\x02" * 12000  # half a second
        await client.send_to(bytes_data=audio)
        await socket.events.put(text({"type": voice_live.DELTA, "delta": "Bra"}))
        self.assertEqual(await client.receive_json_from(), {"type": "delta", "text": "Bra"})
        await client.send_json_to({"type": "stop"})
        self.assertEqual(await client.receive_json_from(), {"type": "final", "text": "Bravo"})
        self.assertEqual((await client.receive_output())["code"], 1000)

        append = socket.sent[1]
        self.assertEqual(append, {"type": "input_audio_buffer.append", "audio": base64.b64encode(audio).decode()})
        self.assertEqual(socket.kinds(), ["session.update", "input_audio_buffer.append", "input_audio_buffer.commit"])
        self.assertTrue(socket.closed)
        # Locks freed, the audio counted (rounded up to a whole second).
        self.assertEqual(self.cache.values, {voice_live._day_key(7): 1})

    async def test_one_session_per_learner(self):
        first = await self.opened()
        await self.refused_after_accept(self.connection(), 4409, "already_listening")
        self.assertEqual(len(self.openai.calls), 1)
        await first.disconnect()

    async def test_the_service_wide_ceiling(self):
        with override_settings(VOICE_LIVE_MAX_CONCURRENT=1):
            first = await self.opened()
            self.learner = 8
            await self.refused_after_accept(self.connection(), 4429, "service_busy")
            self.assertEqual(len(self.openai.calls), 1)
            self.assertNotIn(voice_live._learner_key(8), self.cache.values)
            await first.disconnect()

    async def test_the_daily_budget(self):
        self.cache.values[voice_live._day_key(7)] = 1200
        await self.refused_after_accept(self.connection(), 4429, "daily_limit")
        self.assertEqual(self.openai.calls, [])

    async def test_the_app_leaving_closes_openai_and_frees_the_limits(self):
        client = await self.opened()
        await client.send_to(bytes_data=b"\x00" * 48000)
        await client.disconnect()
        socket = self.openai.sockets[0]
        for _ in range(20):
            if socket.closed:
                break
            await asyncio.sleep(0.01)
        self.assertTrue(socket.closed)
        self.assertEqual(self.cache.values, {voice_live._day_key(7): 1})

    async def test_a_new_session_once_the_last_one_ended(self):
        for _ in range(2):
            client = await self.opened()
            await client.send_json_to({"type": "stop"})
            self.assertEqual((await client.receive_output())["code"], 1000)
        self.assertEqual(len(self.openai.calls), 2)

    async def test_too_much_audio_closes_the_session(self):
        with override_settings(VOICE_LIVE_MAX_SECONDS=1):
            client = self.connection()
            await client.connect()
            await client.receive_json_from()
            await client.send_to(bytes_data=b"\x00" * 30000)
            await client.send_to(bytes_data=b"\x00" * 30000)
            self.assertEqual(await client.receive_json_from(), {"type": "error", "code": "too_much_audio"})
            self.assertEqual((await client.receive_output())["code"], 4413)
        self.assertTrue(self.openai.sockets[0].closed)
        self.assertEqual(self.openai.sockets[0].kinds(), ["session.update", "input_audio_buffer.append"])

    async def test_a_frame_over_a_second_is_refused(self):
        client = await self.opened()
        await client.send_to(bytes_data=b"\x00" * (voice_live.MAX_FRAME_BYTES + 2))
        self.assertEqual(await client.receive_json_from(), {"type": "error", "code": "too_much_audio"})
        self.assertEqual((await client.receive_output())["code"], 4413)

    async def test_the_app_cannot_change_the_session(self):
        client = await self.opened()
        await client.send_json_to({"type": "session.update", "session": {"type": "realtime"}})
        self.assertEqual(await client.receive_json_from(), {"type": "error", "code": "bad_message"})
        self.assertEqual((await client.receive_output())["code"], 4400)
        socket = self.openai.sockets[0]
        self.assertEqual(socket.kinds(), ["session.update"])
        self.assertTrue(socket.closed)

    async def test_the_server_ends_a_session_on_its_deadline(self):
        with override_settings(VOICE_LIVE_MAX_SECONDS=1), mock.patch.object(voice_live, "FINAL_WAIT_SECONDS", 0.2):
            client = self.connection()
            await client.connect()
            await client.receive_json_from()
            await client.send_to(bytes_data=b"\x00" * 4800)
            self.assertEqual(await client.receive_json_from(timeout=3), {"type": "final", "text": "Bravo"})
            self.assertEqual((await client.receive_output(timeout=3))["code"], 1000)
        self.assertEqual(self.openai.sockets[0].kinds()[-1], "input_audio_buffer.commit")
        self.assertTrue(self.openai.sockets[0].closed)

    async def test_no_last_words_still_closes(self):
        self.openai.options["transcript"] = None
        with mock.patch.object(voice_live, "FINAL_WAIT_SECONDS", 0.2):
            client = await self.opened()
            socket = self.openai.sockets[0]

            async def silent(data):  # OpenAI never answers the commit
                socket.sent.append(data)

            socket.send_json = silent
            await client.send_to(bytes_data=b"\x00" * 4800)
            await client.send_json_to({"type": "stop"})
            self.assertEqual((await client.receive_output(timeout=3))["code"], 1000)
        self.assertTrue(socket.closed)
        self.assertEqual(self.cache.values, {voice_live._day_key(7): 1})

    async def test_openai_refusing_the_session(self):
        self.openai.options["refuse"] = True
        await self.refused_after_accept(self.connection(), 4503, "upstream_refused")
        self.assertTrue(self.openai.sockets[0].closed)
        self.assertEqual(self.cache.values, {})

    async def test_without_the_shared_cache_nothing_starts(self):
        # The real helper, with a per-process cache (no strict shared calls).
        with mock.patch.object(voice_live, "_shared", ORIGINAL_SHARED), \
                mock.patch("django.core.cache.cache", SimpleNamespace()):
            await self.refused_after_accept(self.connection(), 4503, "shared_cache_unavailable")
        self.assertEqual(self.openai.calls, [])

    async def test_a_failing_shared_cache_refuses(self):
        def broken(*args, **kwargs):
            raise ConnectionError("synthetic outage")

        with mock.patch.object(voice_live, "_shared", ORIGINAL_SHARED), \
                mock.patch("django.core.cache.cache", SimpleNamespace(strict=broken)):
            await self.refused_after_accept(self.connection(), 4503, "shared_cache_unavailable")
        self.assertEqual(self.openai.calls, [])


ORIGINAL_SHARED = voice_live._shared


class SettingsTests(SimpleTestCase):
    """``config/settings.py`` reads the live settings from the environment."""

    NAMES = {"VOICE_LIVE_ENABLED", "OPENAI_LIVE_TRANSCRIPTION_MODEL", "OPENAI_LIVE_API_KEY",
             "VOICE_LIVE_MAX_SECONDS", "VOICE_LIVE_DAILY_SECONDS", "VOICE_LIVE_MAX_CONCURRENT"}

    def read(self, environ):
        source = (Path(voice_live.__file__).parent.parent / "config" / "settings.py").read_text(encoding="utf-8")
        found = [node for node in ast.parse(source).body
                 if isinstance(node, ast.Assign) and len(node.targets) == 1
                 and getattr(node.targets[0], "id", None) in self.NAMES]
        self.assertEqual({node.targets[0].id for node in found}, self.NAMES)
        values = {"os": SimpleNamespace(environ=environ)}
        exec(compile(ast.Module(body=found, type_ignores=[]), "settings.py", "exec"), values)
        return {name: values[name] for name in self.NAMES}

    def test_defaults(self):
        self.assertEqual(self.read({}), {
            "VOICE_LIVE_ENABLED": False,
            "OPENAI_LIVE_TRANSCRIPTION_MODEL": "gpt-live-transcribe",
            "OPENAI_LIVE_API_KEY": "",
            "VOICE_LIVE_MAX_SECONDS": 15,
            "VOICE_LIVE_DAILY_SECONDS": 1200,
            "VOICE_LIVE_MAX_CONCURRENT": 40,
        })

    def test_from_the_environment(self):
        values = self.read({
            "VOICE_LIVE_ENABLED": "true",
            "OPENAI_LIVE_TRANSCRIPTION_MODEL": "gpt-live-transcribe-2",
            "OPENAI_LIVE_API_KEY": "project-key",
            "VOICE_LIVE_MAX_SECONDS": "10",
            "VOICE_LIVE_DAILY_SECONDS": "600",
            "VOICE_LIVE_MAX_CONCURRENT": "5",
        })
        self.assertEqual(values["VOICE_LIVE_ENABLED"], True)
        self.assertEqual(values["OPENAI_LIVE_TRANSCRIPTION_MODEL"], "gpt-live-transcribe-2")
        self.assertEqual(values["OPENAI_LIVE_API_KEY"], "project-key")
        self.assertEqual((values["VOICE_LIVE_MAX_SECONDS"], values["VOICE_LIVE_DAILY_SECONDS"],
                          values["VOICE_LIVE_MAX_CONCURRENT"]), (10, 600, 5))

    @override_settings(OPENAI_LIVE_TRANSCRIPTION_MODEL="gpt-live-transcribe-2", OPENAI_LIVE_API_KEY="project-key",
                       OPENAI_API_KEY="main-key")
    def test_the_relay_uses_what_is_set(self):
        self.assertEqual(voice_live.model(), "gpt-live-transcribe-2")
        self.assertEqual(voice_live.api_key(), "project-key")
        update = voice_live.session_update(voice_live.model(), [])
        self.assertEqual(update["session"]["audio"]["input"]["transcription"],
                         {"model": "gpt-live-transcribe-2", "language": "en"})

    @override_settings(OPENAI_LIVE_TRANSCRIPTION_MODEL="", OPENAI_LIVE_API_KEY="", OPENAI_API_KEY="main-key")
    def test_fallbacks(self):
        self.assertEqual(voice_live.model(), "gpt-live-transcribe")
        self.assertEqual(voice_live.api_key(), "main-key")
