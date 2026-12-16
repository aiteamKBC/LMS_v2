"""Live listening for the learner app's hands-free quiz, relayed by the LMS.

``voice/answer/`` hears an answer after the learner stops speaking: the app
records, waits for silence, uploads, then waits for the text. Live listening
lets the app move on the moment the expected word is said ("start", "Bravo").

The app never talks to OpenAI and never holds a key. It opens this WebSocket
on the LMS and sends microphone audio (16-bit PCM, mono, 24 kHz). The LMS opens
the transcription session with OpenAI itself, with a configuration fixed here,
and passes back only the words heard. So the server decides everything that
costs money:

- one session per learner at a time (``VOICE_LIVE_MAX_SECONDS`` long at most);
- ``VOICE_LIVE_DAILY_SECONDS`` of audio per learner per UK day;
- ``VOICE_LIVE_MAX_CONCURRENT`` sessions across the whole service;
- the OpenAI connection closes with the learner's, on the deadline, on an
  error, and on anything the app sends besides audio or ``stop``.

Every check runs before OpenAI is contacted. The limits live in the shared
Redis cache; without it the feature refuses to start (fail closed). The route
exists only while ``VOICE_LIVE_ENABLED`` is true.

Messages to the app (JSON text frames): ``ready``, ``delta`` (``text``),
``final`` (``text``) and ``error`` (``code``). Close codes: 4400 bad message,
4401 signed out, 4403 not allowed, 4404 no such quiz, 4409 already listening,
4413 too much audio, 4429 a limit was reached, 4503 unavailable.

Nothing is stored: no audio, no transcript, no key in any log.
"""
import asyncio
import base64
import hashlib
import json
import logging
import math
import secrets
from datetime import datetime
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncWebsocketConsumer
from channels.routing import URLRouter
from channels.sessions import CookieMiddleware
from asgiref.sync import sync_to_async
from django.conf import settings
from django.urls import path

logger = logging.getLogger(__name__)

ROUTE = "ws/learner/voice/live/"
#: The learner_api path the access gate is asked about (it has no HTTP view).
GATE_PATH = "/learner_api/voice/live/"

OPENAI_URL = "wss://api.openai.com/v1/realtime?intent=transcription"
DEFAULT_MODEL = "gpt-live-transcribe"

#: 16-bit PCM, mono, 24 kHz: the only rate OpenAI accepts for this format.
SAMPLE_RATE = 24000
BYTES_PER_SECOND = SAMPLE_RATE * 2
#: One audio frame from the app: at most a second.
MAX_FRAME_BYTES = BYTES_PER_SECOND

UK = ZoneInfo("Europe/London")

#: How long OpenAI has to accept the session configuration.
READY_WAIT_SECONDS = 8
#: After ``stop`` or the deadline: how long the last words have to arrive.
FINAL_WAIT_SECONDS = 4
#: Locks outlive a session by this much, so a crashed worker frees them.
LOCK_GRACE_SECONDS = 30
DAY_KEY_SECONDS = 2 * 24 * 3600

CLOSE_DONE = 1000
CLOSE_BAD_MESSAGE = 4400
CLOSE_SIGNED_OUT = 4401
CLOSE_FORBIDDEN = 4403
CLOSE_NO_QUIZ = 4404
CLOSE_BUSY = 4409
CLOSE_TOO_LONG = 4413
CLOSE_LIMIT = 4429
CLOSE_UNAVAILABLE = 4503

DELTA = "conversation.item.input_audio_transcription.delta"
COMPLETED = "conversation.item.input_audio_transcription.completed"
FAILED = "conversation.item.input_audio_transcription.failed"


class Refused(Exception):
    """A request refused before or during a session: a close code and a reason."""

    def __init__(self, code, reason):
        super().__init__(reason)
        self.code, self.reason = code, reason


# --- settings -----------------------------------------------------------------


def enabled():
    return bool(getattr(settings, "VOICE_LIVE_ENABLED", False))


def model():
    return getattr(settings, "OPENAI_LIVE_TRANSCRIPTION_MODEL", "") or DEFAULT_MODEL


def api_key():
    """A dedicated key (an OpenAI project with its own budget) when set."""
    return getattr(settings, "OPENAI_LIVE_API_KEY", "") or getattr(settings, "OPENAI_API_KEY", "")


def limits():
    return SimpleNamespace(
        max_seconds=int(getattr(settings, "VOICE_LIVE_MAX_SECONDS", 15)),
        daily_seconds=int(getattr(settings, "VOICE_LIVE_DAILY_SECONDS", 20 * 60)),
        concurrent=int(getattr(settings, "VOICE_LIVE_MAX_CONCURRENT", 40)),
    )


def safety_identifier(account_id):
    """A stable hash of the learner (OpenAI asks for one; no name or email)."""
    return hashlib.sha256(f"kbc-learner-{account_id}".encode("utf-8")).hexdigest()


def session_update(model_name, words):
    """The whole session configuration, chosen here: the app cannot change it."""
    transcription = {"model": model_name, "language": "en"}
    if words:
        transcription["keywords"] = words
    return {
        "type": "session.update",
        "session": {
            "type": "transcription",
            "audio": {
                "input": {
                    "format": {"type": "audio/pcm", "rate": SAMPLE_RATE},
                    "noise_reduction": {"type": "near_field"},
                    "transcription": transcription,
                    "turn_detection": None,
                },
            },
        },
    }


# --- the handshake ------------------------------------------------------------


def _header(scope, name):
    wanted = name.lower().encode("latin-1")
    for key, value in scope.get("headers") or []:
        if key.lower() == wanted:
            return value.decode("latin-1")
    return None


def handshake_refusal(scope):
    """Why a connection is not even accepted, or None.

    A browser cannot put ``X-Requested-With`` on a WebSocket, so a page on
    another site cannot open this socket with the learner's cookie: this is
    the WebSocket form of the JSON API's CSRF defence. A browser always sends
    ``Origin``; when one is sent it must be this site.
    """
    if _header(scope, "x-requested-with") != "XMLHttpRequest":
        return "missing_requested_with"
    origin = _header(scope, "origin")
    if origin is not None:
        from django.http.request import validate_host

        host = urlsplit(origin).hostname or ""
        if not validate_host(host, settings.ALLOWED_HOSTS):
            return "origin_not_allowed"
    return None


def _expected_words(value):
    from .voice_answer import expected_words

    return expected_words(value)


def parse_request(scope):
    """``?quiz=<id>&expected=<words>`` -> ``(quiz id, keywords)``.

    The words only steer recognition towards what the learner was asked to
    say; they are cleaned like ``voice/answer/``'s and change no cost.
    """
    query = parse_qs((scope.get("query_string") or b"").decode("latin-1"))
    quiz = (query.get("quiz") or [""])[0]
    if not quiz.isdigit() or len(quiz) > 10:
        raise Refused(CLOSE_NO_QUIZ, "quiz_required")
    return int(quiz), _expected_words((query.get("expected") or [""])[0])


def _quiz_exists(quiz_id):
    from .quizzes import _conn

    with _conn().cursor() as cursor:
        cursor.execute("SELECT 1 FROM curriculum.quizzes WHERE id = %s", [quiz_id])
        return cursor.fetchone() is not None


def authorise(cookies, quiz_id):
    """The signed-in learner's account id, or ``Refused``. No OpenAI call here.

    The same checks as ``/learner_api/`` (session, the transition gate, the
    programme start), then this route's own: learners only, and a real quiz.
    """
    from django.db import DatabaseError
    from login.api_gate import refusal_for
    from login.sessions import authenticate_request, session_unreadable

    request = SimpleNamespace(COOKIES=cookies or {})
    try:
        account = authenticate_request(request)
        if account is None:
            if session_unreadable(request):
                raise Refused(CLOSE_UNAVAILABLE, "session_unreadable")
            raise Refused(CLOSE_SIGNED_OUT, "unauthenticated")
        if getattr(account, "role", None) != "learner":
            raise Refused(CLOSE_FORBIDDEN, "learners_only")
        refusal = refusal_for(GATE_PATH, account, method="POST")
        if refusal is not None:
            if refusal.status_code == 503:
                raise Refused(CLOSE_UNAVAILABLE, "access_unavailable")
            raise Refused(CLOSE_FORBIDDEN, "not_allowed")
        if not _quiz_exists(quiz_id):
            raise Refused(CLOSE_NO_QUIZ, "quiz_not_found")
    except DatabaseError as exc:
        raise Refused(CLOSE_UNAVAILABLE, "database_unavailable") from exc
    return account.id


# --- limits (shared cache only) -----------------------------------------------


def _shared(name, *args, **kwargs):
    """The shared cache server or nothing: a per-process count limits nothing."""
    from django.core.cache import cache

    strict = getattr(cache, "strict", None)
    if strict is None:
        raise Refused(CLOSE_UNAVAILABLE, "shared_cache_unavailable")
    try:
        return strict(name, *args, **kwargs)
    except Exception as exc:  # noqa: BLE001 - every cache failure refuses
        raise Refused(CLOSE_UNAVAILABLE, "shared_cache_unavailable") from exc


def _learner_key(account_id):
    return f"voice-live:learner:{account_id}"


def _slot_key(slot):
    return f"voice-live:slot:{slot}"


def _day_key(account_id, now=None):
    day = (now or datetime.now(UK)).astimezone(UK).date().isoformat()
    return f"voice-live:day:{day}:{account_id}"


def acquire(account_id, token, rules):
    """Reserve this learner's one session and a service-wide slot.

    Returns the slot number. Raises ``Refused`` when the learner has used the
    day's audio, already has a session open, or every slot is taken.
    """
    used = _shared("get", _day_key(account_id)) or 0
    if used >= rules.daily_seconds:
        raise Refused(CLOSE_LIMIT, "daily_limit")
    hold = rules.max_seconds + LOCK_GRACE_SECONDS
    if not _shared("add", _learner_key(account_id), token, timeout=hold):
        raise Refused(CLOSE_BUSY, "already_listening")
    for slot in range(rules.concurrent):
        if _shared("add", _slot_key(slot), token, timeout=hold):
            return slot
    _release_key(_learner_key(account_id), token)
    raise Refused(CLOSE_LIMIT, "service_busy")


def _release_key(key, token):
    if _shared("get", key) == token:
        _shared("delete", key)


def release(account_id, token, slot, seconds):
    """Free the locks this session holds and count the audio it used."""
    try:
        _release_key(_learner_key(account_id), token)
        if slot is not None:
            _release_key(_slot_key(slot), token)
        if seconds > 0:
            key = _day_key(account_id)
            _shared("add", key, 0, timeout=DAY_KEY_SECONDS)
            _shared("incr", key, seconds)
    except Refused:
        # The locks expire on their own; the count is a few seconds short.
        logger.warning("Voice live: could not release a session's limits")


# --- OpenAI -------------------------------------------------------------------


async def open_upstream(key, identifier):
    """``(http session, websocket)`` to OpenAI's realtime transcription."""
    import aiohttp

    http = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=None, sock_connect=10))
    try:
        socket = await http.ws_connect(
            OPENAI_URL,
            headers={"Authorization": f"Bearer {key}", "OpenAI-Safety-Identifier": identifier},
            heartbeat=15,
        )
    except BaseException:
        await http.close()
        raise
    return http, socket


async def next_event(socket, timeout=None):
    """The next JSON event from OpenAI, or None once the socket has closed."""
    import aiohttp

    message = await asyncio.wait_for(socket.receive(), timeout)
    if message.type != aiohttp.WSMsgType.TEXT:
        return None
    try:
        event = json.loads(message.data)
    except ValueError:
        return None
    return event if isinstance(event, dict) else None


# --- the consumer -------------------------------------------------------------


class VoiceLiveConsumer(AsyncWebsocketConsumer):

    async def connect(self):
        self.account_id = None
        self.slot = None
        self.token = secrets.token_hex(12)
        self.rules = limits()
        self.sent_bytes = 0
        self.http = self.upstream = None
        self.tasks = []
        self.stopping = False
        self.finished = False
        self.reason = "closed"

        if not enabled() or not api_key():
            await self.close()
            return
        refusal = handshake_refusal(self.scope)
        if refusal is not None:
            logger.info("Voice live refused before accept: %s", refusal)
            await self.close()
            return
        await self.accept()
        try:
            quiz_id, words = parse_request(self.scope)
            self.account_id = await database_sync_to_async(authorise)(self.scope.get("cookies") or {}, quiz_id)
            self.slot = await sync_to_async(acquire)(self.account_id, self.token, self.rules)
            await self._open(words)
        except Refused as refused:
            await self._refuse(refused)
            return
        except Exception:  # noqa: BLE001 - any failure closes the session cleanly
            logger.exception("Voice live session could not be opened")
            await self._refuse(Refused(CLOSE_UNAVAILABLE, "unavailable"))
            return
        await self.send(text_data=json.dumps({"type": "ready", "maxSeconds": self.rules.max_seconds}))
        self.tasks.append(asyncio.ensure_future(self._pump()))
        self.tasks.append(asyncio.ensure_future(self._deadline()))

    async def _open(self, words):
        self.http, self.upstream = await open_upstream(api_key(), safety_identifier(self.account_id))
        await self.upstream.send_json(session_update(model(), words))
        loop = asyncio.get_running_loop()
        until = loop.time() + READY_WAIT_SECONDS
        while True:
            left = until - loop.time()
            if left <= 0:
                raise Refused(CLOSE_UNAVAILABLE, "upstream_timeout")
            try:
                event = await next_event(self.upstream, left)
            except asyncio.TimeoutError as exc:
                raise Refused(CLOSE_UNAVAILABLE, "upstream_timeout") from exc
            if event is None or event.get("type") == "error":
                raise Refused(CLOSE_UNAVAILABLE, "upstream_refused")
            if event.get("type") == "session.updated":
                return

    async def receive(self, text_data=None, bytes_data=None):
        if self.finished or self.upstream is None:
            return
        if bytes_data is not None:
            if self.stopping:
                return
            if len(bytes_data) > MAX_FRAME_BYTES or self.sent_bytes + len(bytes_data) > self._max_bytes():
                await self._fail(Refused(CLOSE_TOO_LONG, "too_much_audio"))
                return
            self.sent_bytes += len(bytes_data)
            await self.upstream.send_json({
                "type": "input_audio_buffer.append",
                "audio": base64.b64encode(bytes_data).decode("ascii"),
            })
            return
        try:
            message = json.loads(text_data or "")
        except ValueError:
            message = None
        if isinstance(message, dict) and message.get("type") == "stop" and len(message) == 1:
            await self._commit()
            return
        await self._fail(Refused(CLOSE_BAD_MESSAGE, "bad_message"))

    async def disconnect(self, code):
        await self._finish()

    # --- inside a session ---

    def _max_bytes(self):
        return self.rules.max_seconds * BYTES_PER_SECOND

    async def _pump(self):
        """OpenAI's events, passed on as words only."""
        try:
            while not self.finished:
                event = await next_event(self.upstream)
                if event is None:
                    break
                kind = event.get("type")
                if kind == DELTA:
                    await self.send(text_data=json.dumps({"type": "delta", "text": str(event.get("delta") or "")}))
                elif kind == COMPLETED:
                    await self.send(text_data=json.dumps({"type": "final", "text": str(event.get("transcript") or "")}))
                    self.reason = "final"
                    break
                elif kind in ("error", FAILED):
                    await self.send(text_data=json.dumps({"type": "error", "code": "transcription_failed"}))
                    self.reason = "upstream_error"
                    break
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            logger.exception("Voice live: the OpenAI connection failed")
            self.reason = "upstream_failed"
        await self._end(CLOSE_DONE)

    async def _deadline(self):
        await asyncio.sleep(self.rules.max_seconds)
        if not self.finished:
            self.reason = "deadline"
            await self._commit()

    async def _commit(self):
        """No more audio: ask for the last words, then close either way."""
        if self.stopping or self.finished:
            return
        self.stopping = True
        if self.sent_bytes == 0:
            await self._end(CLOSE_DONE)
            return
        await self.upstream.send_json({"type": "input_audio_buffer.commit"})
        self.tasks.append(asyncio.ensure_future(self._last_words()))

    async def _last_words(self):
        await asyncio.sleep(FINAL_WAIT_SECONDS)
        if not self.finished:
            self.reason = "no_final"
            await self._end(CLOSE_DONE)

    async def _refuse(self, refused):
        self.reason = refused.reason
        try:
            await self.send(text_data=json.dumps({"type": "error", "code": refused.reason}))
        except Exception:  # noqa: BLE001 - the socket may already be gone
            pass
        await self._end(refused.code)

    async def _fail(self, refused):
        await self._refuse(refused)

    async def _end(self, code):
        await self._finish()
        try:
            await self.close(code=code)
        except Exception:  # noqa: BLE001
            pass

    async def _finish(self):
        """Close OpenAI, free the limits, once."""
        if self.finished:
            return
        self.finished = True
        current = asyncio.current_task()
        for task in self.tasks:
            if task is not current:
                task.cancel()
        if self.upstream is not None:
            try:
                await self.upstream.close()
            except Exception:  # noqa: BLE001
                pass
        if self.http is not None:
            try:
                await self.http.close()
            except Exception:  # noqa: BLE001
                pass
        if self.account_id is not None and self.slot is not None:
            seconds = math.ceil(self.sent_bytes / BYTES_PER_SECOND)
            await sync_to_async(release)(self.account_id, self.token, self.slot, seconds)
            logger.info("Voice live session ended: %s, %ss of audio", self.reason, seconds)


class VoiceLiveASGI:
    """Add the live listening route without changing the other WebSockets.

    The route exists only while ``VOICE_LIVE_ENABLED`` is on; otherwise the
    path is passed on unchanged, and nothing answers it.
    """

    def __init__(self, existing):
        self.existing = existing
        self.live = CookieMiddleware(URLRouter([path(ROUTE, VoiceLiveConsumer.as_asgi())]))

    async def __call__(self, scope, receive, send):
        if scope.get("type") == "websocket" and enabled() and scope.get("path", "") == "/" + ROUTE:
            await self.live(scope, receive, send)
            return
        await self.existing(scope, receive, send)
