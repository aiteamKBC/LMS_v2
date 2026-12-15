"""Short spoken answers for the learner app's hands-free quiz.

The Kent Learner phone app reads a quiz question aloud, then the learner says
an answer ("option B", "yes", "repeat"). This endpoint turns that short
recording into text and nothing else: the app matches the text against the
question's fixed choices and submits the quiz through the usual quiz API.

Unlike ``reflection/transcribe/`` it makes ONE OpenAI call (transcription):
no moderation and no reflection review, because the text is never stored or
shown as learner content, and a two-word answer is not a weak reflection.

Limits, all per signed-in account:
    - a recording of at most ``MAX_AUDIO_BYTES`` (about 10 seconds of the
      app's 16 kHz mono AAC);
    - ``DAILY_LIMIT`` recordings a UK day, counted on the shared cache. A cache
      outage lets the request through (as ``config/request_throttle.py``):
      the limit protects cost and must never stop a quiz on its own.

The recording is read once, sent to OpenAI and dropped: it is never saved.
"""
import logging
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.cache import cache
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .reflection_ai import _error, _openai_client, _transcription_language_options

logger = logging.getLogger(__name__)

UK = ZoneInfo("Europe/London")

#: About 10 seconds of 16 kHz mono AAC (the app records at 32 kbps).
MAX_AUDIO_BYTES = 400 * 1024

#: A ten-question quiz takes about 25-35 answers (answer, confirm, a retry).
DAILY_LIMIT = 200

ALLOWED_CONTENT_TYPES = {
    "audio/mp4",
    "audio/m4a",
    "audio/x-m4a",
    "audio/aac",
    "audio/mpeg",
    "audio/wav",
    "audio/x-wav",
    "audio/webm",
    "audio/ogg",
}

#: What the app may name as the moment of the answer (logs only).
CONTEXTS = {"quiz_start", "quiz_answer", "confirm", "submit"}

MAX_EXPECTED_WORDS = 30
MAX_EXPECTED_WORD_CHARS = 80


def expected_words(value):
    """``"option A, option B, yes"`` -> ``["option A", "option B", "yes"]``.

    Short, printable and few: they only steer the transcription towards the
    words the learner was asked to say. Anything else is dropped.
    """
    words = []
    for part in str(value or "").split(","):
        word = " ".join(part.split())
        if not word or len(word) > MAX_EXPECTED_WORD_CHARS or not word.isprintable():
            continue
        if word not in words:
            words.append(word)
        if len(words) == MAX_EXPECTED_WORDS:
            break
    return words


def transcription_prompt(words):
    prompt = (
        "The speaker is a UK apprentice answering a quiz question aloud in British English. "
        "The answer is short, usually one of a few choices."
    )
    if words:
        prompt += " Expected words: " + ", ".join(words) + "."
    return prompt


def daily_key(who, now=None):
    day = datetime.fromtimestamp(now or time.time(), UK).strftime("%Y%m%d")
    return f"voice-answer:{who}:{day}"


def over_daily_limit(who, now=None):
    """Count one recording for today (UK); True once ``DAILY_LIMIT`` is passed."""
    key = daily_key(who, now)
    try:
        cache.add(key, 0, timeout=26 * 3600)
        count = cache.incr(key)
    except Exception:  # noqa: BLE001 - the cache must never stop a quiz
        logger.warning("Voice answer limit cache unavailable; allowing request", exc_info=True)
        return False
    return count > DAILY_LIMIT


def _who(request):
    account = getattr(request, "login_account", None)
    account_id = getattr(account, "id", None)
    return f"a{account_id}" if account_id is not None else None


@csrf_exempt
@require_POST
def transcribe_voice_answer(request):
    who = _who(request)
    if who is None:
        return _error("Please sign in.", 401, "unauthenticated")
    if not settings.OPENAI_API_KEY:
        return _error("Voice answers are not configured.", 503, "openai_not_configured")

    uploaded = request.FILES.get("audio")
    if uploaded is None:
        return _error("No audio recording was provided.", 400, "missing_audio")
    if uploaded.size <= 0:
        return _error("The audio recording is empty.", 400, "empty_audio")
    if uploaded.size > MAX_AUDIO_BYTES:
        return _error("The recording is too long. Please give a short answer.", 413, "audio_too_large")
    content_type = (uploaded.content_type or "").split(";", 1)[0].lower()
    if content_type not in ALLOWED_CONTENT_TYPES:
        return _error("This audio format is not supported.", 415, "unsupported_audio")

    if over_daily_limit(who):
        return _error(
            "You've used voice answers a lot today. Please answer on the screen.",
            429,
            "voice_limit_reached",
        )

    client = _openai_client()
    if client is None:
        return _error("Voice answers are unavailable on the server.", 503, "openai_package_missing")

    words = expected_words(request.POST.get("expected"))
    context = request.POST.get("context")
    context = context if context in CONTEXTS else "quiz_answer"
    try:
        uploaded.seek(0)
        transcription = client.audio.transcriptions.create(
            model=settings.OPENAI_TRANSCRIPTION_MODEL,
            file=(uploaded.name or "answer.m4a", uploaded.read(), content_type),
            prompt=transcription_prompt(words),
            **_transcription_language_options(settings.OPENAI_TRANSCRIPTION_MODEL),
        )
        text = " ".join((getattr(transcription, "text", "") or "").split())
    except Exception:
        logger.exception("Voice answer transcription failed: context=%s bytes=%s", context, uploaded.size)
        return _error("We could not hear the answer right now. Please answer on the screen.", 502,
                      "voice_processing_failed")
    if not text:
        return _error("No clear speech was detected. Please say the answer again.", 422, "no_speech")
    # Lengths only: what the learner said is not logged.
    logger.info("Voice answer: context=%s bytes=%s chars=%s", context, uploaded.size, len(text))
    return JsonResponse({"text": text, "language": "en-GB"})
