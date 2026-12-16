"""Live listening relayed by the LMS: access, limits, failures, settings. No database, no OpenAI.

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
        self.values, self.log, self.down = {}, [], False

    def __call__(self, name, *args, **kwargs):
        if self.down:  # what the real ``_shared`` raises when Redis fails
            raise voice_live.Refused(4503, "shared_cache_unavailable")
        self.log.append((name, *args))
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


def account(role="learner", pk=7, subject_id=501):
    return SimpleNamespace(id=pk, pk=pk, role=role, subject_id=subject_id)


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
        access = kwargs.pop("access", "ok")
        patched, api_gate = gate(**kwargs)
        self.asked = []

        def quiz_access(enrolment_id, quiz):
            self.asked.append((enrolment_id, quiz))
            return access

        with patched, mock.patch.object(voice_live, "_quiz_access", quiz_access):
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
        self.assertEqual(self.refused(access="missing"), (4404, "quiz_not_found"))

    def test_only_a_quiz_of_the_learners_own_modules(self):
        self.assertEqual(self.refused(access="not_assigned"), (4403, "quiz_not_assigned"))
        self.assertEqual(self.asked, [(501, 12)])


class Cursor:
    """The enrolment database, answering the three reads ``_quiz_access`` makes."""

    def __init__(self, quiz=True, linked=True):
        self.quiz, self.linked, self.executed, self.row = quiz, linked, [], None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params):
        self.executed.append((sql, params))
        self.row = (1,) if ("quiz_component_links" in sql and self.linked) or (
            "quiz_component_links" not in sql and self.quiz) else None

    def fetchone(self):
        return self.row


class QuizAccessTests(SimpleTestCase):
    """``_quiz_access``: a quiz linked to a visible component of an assigned module."""

    def check(self, *, quiz=True, linked=True, modules=(("MOD-A", "A"), ("MOD-B", "B")), enrolment=501):
        cursor = Cursor(quiz=quiz, linked=linked)
        connection = SimpleNamespace(cursor=lambda: cursor)
        rows_asked = []

        def subject_rows(cur, sql, enrolment_id):
            rows_asked.append((sql, enrolment_id))
            return list(modules)

        stand_ins = {
            "learner_api.quizzes": SimpleNamespace(_conn=lambda: connection),
            "learner_api.student_activity": SimpleNamespace(CURRENT_SUBJECTS_SQL="CURRENT SUBJECTS"),
            "learner_api.subject_cache": SimpleNamespace(subject_rows=subject_rows),
            "curriculum_api.week_visibility": SimpleNamespace(visible_child_sql=lambda alias: f"VISIBLE({alias})"),
        }
        with mock.patch.dict(sys.modules, stand_ins):
            return voice_live._quiz_access(enrolment, 12), cursor, rows_asked

    def test_a_quiz_in_an_assigned_module(self):
        access, cursor, rows_asked = self.check()
        self.assertEqual(access, "ok")
        self.assertEqual(rows_asked, [("CURRENT SUBJECTS", 501)])
        sql, params = cursor.executed[-1]
        self.assertIn("c.module_catalogue_id = ANY(%s)", sql)
        self.assertIn("VISIBLE(c)", sql)
        self.assertEqual(params, [12, ["MOD-A", "MOD-B"]])

    def test_a_quiz_of_another_module(self):
        self.assertEqual(self.check(linked=False)[0], "not_assigned")

    def test_no_assigned_module(self):
        access, cursor, _ = self.check(modules=())
        self.assertEqual(access, "not_assigned")
        self.assertEqual(len(cursor.executed), 1)

    def test_no_learner_record(self):
        access, _, rows_asked = self.check(enrolment=None)
        self.assertEqual(access, "not_assigned")
        self.assertEqual(rows_asked, [])

    def test_an_unknown_quiz(self):
        access, cursor, rows_asked = self.check(quiz=False)
        self.assertEqual(access, "missing")
        self.assertEqual(rows_asked, [])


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
        # The reserved allowance was refunded and both locks freed.
        self.assertEqual(self.cache.values, {voice_live._day_key(7): 0})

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


class BudgetTests(LiveTestCase):
    """The day's audio: reserved before a session, settled before its lock is freed."""

    async def test_the_last_second_of_the_day(self):
        day = voice_live._day_key(7)
        self.cache.values[day] = 1199
        client = self.connection()
        await client.connect()
        self.assertEqual(await client.receive_json_from(), {"type": "ready", "maxSeconds": 1})
        self.assertEqual(self.cache.values[day], 1200)  # reserved before any audio
        await client.send_to(bytes_data=b"\x00" * 30000)
        await client.send_to(bytes_data=b"\x00" * 30000)  # past the one second left
        self.assertEqual(await client.receive_json_from(), {"type": "error", "code": "too_much_audio"})
        self.assertEqual((await client.receive_output())["code"], 4413)
        self.assertEqual(self.cache.values[day], 1200)
        await self.refused_after_accept(self.connection(), 4429, "daily_limit")
        self.assertEqual(self.cache.values[day], 1200)
        self.assertEqual(len(self.openai.calls), 1)

    async def test_the_deadline_is_the_time_left_in_the_day(self):
        self.cache.values[voice_live._day_key(7)] = 1199
        with mock.patch.object(voice_live, "FINAL_WAIT_SECONDS", 0.2):
            client = self.connection()
            await client.connect()
            await client.receive_json_from()
            await client.send_to(bytes_data=b"\x00" * 4800)
            self.assertEqual(await client.receive_json_from(timeout=3), {"type": "final", "text": "Bravo"})
        self.assertEqual(self.cache.values[voice_live._day_key(7)], 1200)

    async def test_a_session_holds_its_whole_allowance_while_open(self):
        client = await self.opened()
        self.assertEqual(self.cache.values[voice_live._day_key(7)], 15)
        for _ in range(2):  # two seconds, a second a frame
            await client.send_to(bytes_data=b"\x00" * 48000)
        await client.send_json_to({"type": "stop"})
        await client.receive_json_from()
        self.assertEqual((await client.receive_output())["code"], 1000)
        self.assertEqual(self.cache.values[voice_live._day_key(7)], 2)

    async def test_the_count_is_settled_before_the_lock_is_freed(self):
        client = await self.opened()
        await self.refused_after_accept(self.connection(), 4409, "already_listening")
        await client.send_json_to({"type": "stop"})
        self.assertEqual((await client.receive_output())["code"], 1000)
        refund = self.cache.log.index(("incr", voice_live._day_key(7), -15))
        unlock = self.cache.log.index(("delete", voice_live._learner_key(7)))
        self.assertLess(refund, unlock)
        self.assertEqual(self.cache.values, {voice_live._day_key(7): 0})

    async def test_the_cache_failing_while_a_session_ends(self):
        client = await self.opened()
        await client.send_to(bytes_data=b"\x00" * 48000)
        self.cache.down = True
        await client.send_json_to({"type": "stop"})
        await client.receive_json_from()
        self.assertEqual((await client.receive_output())["code"], 1000)
        self.assertTrue(self.openai.sockets[0].closed)
        # Nothing refunded: the whole allowance stays counted, the lock expires.
        self.assertEqual(self.cache.values[voice_live._day_key(7)], 15)
        self.assertIn(voice_live._learner_key(7), self.cache.values)


class FailureTests(LiveTestCase):
    """OpenAI slow or failing: the session ends, OpenAI is closed, the limits settled."""

    def assert_settled(self, seconds=0):
        self.assertEqual(self.cache.values, {voice_live._day_key(7): seconds})

    async def test_client_gone_before_ready_releases_the_session(self):
        http, socket = Http(), Upstream()
        with mock.patch.object(voice_live, "open_upstream", mock.AsyncMock(return_value=(http, socket))), \
                mock.patch.object(voice_live.VoiceLiveConsumer, "send", side_effect=OSError("client gone")) as send:
            client = self.connection()
            self.assertTrue((await client.connect())[0])
            await client.wait()
            self.assertEqual(json.loads(send.await_args.kwargs["text_data"])["type"], "ready")
        self.assertTrue(socket.closed and http.closed)
        self.assert_settled()
        retry = await self.opened()
        await retry.disconnect()

    async def test_cancel_during_configuration_closes_both_connections(self):
        http, socket = Http(), Upstream()
        configuring = asyncio.Event()

        async def waiting(data):
            self.assertEqual(data["type"], "session.update")
            configuring.set()
            await asyncio.Future()

        socket.send_json = waiting
        with mock.patch.object(voice_live, "open_upstream", mock.AsyncMock(return_value=(http, socket))):
            client = self.connection()
            await client.connect()
            await asyncio.wait_for(configuring.wait(), 2)
            client.stop()
            await client.wait()
            self.assertTrue(client.future.cancelled())
        self.assertTrue(socket.closed and http.closed)
        self.assert_settled()
        retry = await self.opened()
        await retry.disconnect()

    async def test_cancel_during_reservation_refunds_a_late_lease(self):
        reserved, resume = asyncio.Event(), asyncio.Event()
        original = voice_live.sync_to_async

        def defer_result(fn):
            if fn is not voice_live.acquire:
                return original(fn)

            async def delayed(*args):
                lease = await original(fn)(*args)
                reserved.set()
                await resume.wait()
                return lease

            return delayed

        with mock.patch.object(voice_live, "sync_to_async", defer_result):
            client = self.connection()
            await client.connect()
            await asyncio.wait_for(reserved.wait(), 2)
            client.stop()
            resume.set()
            await client.wait()
            self.assertTrue(client.future.cancelled())
        self.assertEqual(self.openai.calls, [])
        self.assert_settled()
        retry = await self.opened()
        await retry.disconnect()

    async def test_a_slow_connection_to_openai(self):
        async def slow(key, identifier):
            self.openai.calls.append((key, identifier))
            await asyncio.sleep(5)

        with mock.patch.object(voice_live, "open_upstream", slow), \
                mock.patch.object(voice_live, "READY_WAIT_SECONDS", 0.2):
            await self.refused_after_accept(self.connection(), 4503, "upstream_timeout")
        self.assert_settled()

    async def test_openai_never_accepting_the_configuration(self):
        async def silent(key, identifier):
            socket = Upstream()

            async def ignore(data):
                socket.sent.append(data)

            socket.send_json = ignore
            self.openai.sockets.append(socket)
            return Http(), socket

        with mock.patch.object(voice_live, "open_upstream", silent), \
                mock.patch.object(voice_live, "READY_WAIT_SECONDS", 0.2):
            await self.refused_after_accept(self.connection(), 4503, "upstream_timeout")
        self.assertTrue(self.openai.sockets[0].closed)
        self.assert_settled()

    async def test_a_connection_that_fails_while_sending(self):
        client = await self.opened()
        socket = self.openai.sockets[0]

        async def broken(data):
            raise ConnectionResetError("synthetic")

        socket.send_json = broken
        await client.send_to(bytes_data=b"\x00" * 4800)
        self.assertEqual(await client.receive_json_from(), {"type": "error", "code": "upstream_failed"})
        self.assertEqual((await client.receive_output())["code"], 4503)
        self.assertTrue(socket.closed)
        self.assert_settled(1)

    async def test_a_send_that_never_completes(self):
        client = await self.opened()
        socket = self.openai.sockets[0]

        async def stuck(data):
            await asyncio.sleep(5)

        socket.send_json = stuck
        with mock.patch.object(voice_live, "SEND_WAIT_SECONDS", 0.2):
            await client.send_to(bytes_data=b"\x00" * 4800)
            self.assertEqual(await client.receive_json_from(timeout=3), {"type": "error", "code": "upstream_failed"})
            self.assertEqual((await client.receive_output(timeout=3))["code"], 4503)
        self.assertTrue(socket.closed)
        self.assert_settled(1)

    async def test_an_openai_close_that_hangs(self):
        client = await self.opened()
        socket = self.openai.sockets[0]

        async def hang():
            socket.closed = True
            await asyncio.sleep(5)

        socket.close = hang
        with mock.patch.object(voice_live, "CLOSE_WAIT_SECONDS", 0.2):
            await client.send_to(bytes_data=b"\x00" * 4800)
            await client.disconnect()
            for _ in range(100):
                if voice_live._learner_key(7) not in self.cache.values:
                    break
                await asyncio.sleep(0.01)
        self.assert_settled(1)


class ChannelLayerTests(SimpleTestCase):

    @override_settings(CHANNEL_LAYERS={"default": {
        "BACKEND": "channels_redis.core.RedisChannelLayer", "CONFIG": {"hosts": [("127.0.0.1", 6379)]}}})
    def test_live_listening_needs_no_channel_layer(self):
        from channels.layers import get_channel_layer

        self.assertIsNone(get_channel_layer(voice_live.VoiceLiveConsumer.channel_layer_alias))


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
