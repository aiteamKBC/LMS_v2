"""Spoken clips for the learner app's hands-free journey (Learning on the go).

The Kent Learner phone app greets the learner, says "It's quiz time", reads
each quiz question and its options, and says back what was chosen. This
endpoint gives it those words as audio, in OpenAI's ``marin`` voice.

It never speaks text the app sends. The app asks for clips by kind:

    {"phrase": "question_of", "args": {"at": 1, "total": 3}}   fixed wording
    {"quizId": 12, "questionId": 340}                          a question's text
    {"quizId": 12, "answerId": 901}                            an option's text

and the server builds every word itself (the learner's first name, a quiz's
title, its questions and options come from the LMS). Each clip is generated
ONCE, kept in storage, and served to everyone after that: the first learner
on a quiz pays for its audio, the rest hear it at once and for free.

Option phrases use letters unless the app requests ``args.style="number"``.
The app plays ``earphones_tip`` once after the welcome and ``speak_after_tone``
once before the first quiz question. Both are separate, cacheable clips.

Generation uses the Realtime API (``gpt-realtime-2.1-mini``): OpenAI's speech
models (``tts-1``, ``gpt-4o-mini-tts``) shut down on 6 January 2027. The model
is told to read the text exactly; its own transcript of what it said is
compared with the text, and a clip that doesn't match is asked for again,
then refused (the app's conversation then pauses; it never mixes voices).

Limits, per signed-in account: ``MAX_CLIPS`` per request. No daily limit:
every clip is the LMS's own content (fixed lines, quiz questions and
options), made once and then served to everyone, so the cost is bounded by
the content itself.
"""
import asyncio
import base64
import difflib
import hashlib
import html
import io
import json
import logging
import re
import wave

import aiohttp

from django.conf import settings
from django.core.cache import cache
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .reflection_ai import _error

logger = logging.getLogger(__name__)


MODEL = "gpt-realtime-2.1-mini"
VOICE = "marin"
#: Bump when the wording rules or the voice instructions change: new clips.
VERSION = 2

MAX_CLIPS = 16
#: New clips at once (each is one Realtime session).
PARALLEL = 4
MAX_TEXT_CHARS = 1200
#: Each generation's own time limit, well inside the site's 55 s.
GENERATION_SECONDS = 25
SAMPLE_RATE = 24000

#: Spoken as a response of its own, with no conversation (OpenAI's way to
#: have the model say a given text): asking it inside a conversation made it
#: read tags aloud or answer the line, 8 lines in 15; this way 54 in 54.
INSTRUCTIONS = (
    "You are the calm, warm reading voice of a UK college's learning app. "
    "Say exactly the following, word for word, and nothing else. "
    "Do not greet, answer, explain or add anything:\n"
)

LETTERS = "ABCDEFGHIJ"
NUMBER_NAMES = (
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
    "sixteen seventeen eighteen nineteen twenty"
).split()

#: Match the option commands recognised on the learner's phone.
OPTION_WORDS = {letter: f"Option {letter}" for letter in LETTERS}
NUMBERED_OPTIONS = {letter: f"option {NUMBER_NAMES[i]}" for i, letter in enumerate(LETTERS, 1)}

#: Every fixed line the app may ask for, word for word as the app's own
#: (the phone speaks the same words when a clip can't be had).
PHRASES = {
    "welcome": "Hello{name}. {week} Sit back and listen.",
    "earphones_tip": "Tip: with earphones, I can hear you better.",
    "welcome_back": "Welcome back{name}. Picking up where you left off.",
    "week_done": "That's everything for this week. Well done{name}.",
    "mic_needed": "Quizzes need the microphone, so they will wait for you on the Learn page.",
    "quiz_time": "It's quiz time: {title}. {count} Say start to take it now, or skip to keep listening.",
    "quiz_retake_time": "It's quiz time: {title}. {score} Say retake to try again, or skip to keep listening.",
    "outside_hours_ahead": (
        "It's outside working hours, so you can answer now, "
        "and I'll ask which working day and time to record it for."
    ),
    "quiz_resume": "Let's finish {title}. You've answered {done} of {total}.",
    "quiz_intro": "{title}. {count} After each, say the option you choose, or skip to come back to it later.",
    "speak_after_tone": "Speak after the tone.",
    "question_of": "Question {at} of {total}.",
    "choose_one": "Choose one.",
    "choose_all": "Choose all that apply.",
    "option": "{word}.",
    "say_option": "Say {options}.",
    "say_options_multiple": "Say every option you choose, like {example}.",
    "did_not_catch": "Sorry, I didn't catch that.",
    "you_chose": "You chose {letters}.",
    "confirm_hint": "Say yes, or no to choose again.",
    "question_skipped": "No problem, we'll come back to it.",
    "skipped_left": "You left {count} {noun} empty. Say yes to answer {pronoun} now, or no to carry on.",
    "reflection_offer": (
        "All questions answered. Would you like to add a reflection? "
        "Say yes to record it, or no to send without one."
    ),
    "reflection_go": "Go ahead, I'm listening. Pause for a few seconds when you've finished.",
    "reflection_again": "I couldn't use that. Please say your reflection once more.",
    "reflection_got": "Thank you, your reflection is ready.",
    "finish_offer": (
        "That's finished. Would you like to add a reflection? "
        "Say yes to record it, or no to carry on."
    ),
    "finish_kept": (
        "It's outside working hours, so I've kept it for you. "
        "Finish it in the app during working hours."
    ),
    "finish_reflection_later": (
        "I couldn't record your reflection, so I've kept this one for you. "
        "Finish it in the app when you're ready."
    ),
    "reflection_later": (
        "I couldn't record your reflection. Your answers are saved: finish the quiz on the quiz page later."
    ),
    "submit_ask": "Say submit to send your answers now, or later to keep them for later.",
    "sending": "Sending your answers.",
    "passed": "You scored {percent} percent. Well done, you passed.",
    "not_passed": "You scored {percent} percent. Not passed this time: it will come back to try again.",
    "when_ask": (
        "Which working day and time did you do this quiz? "
        "Say a day and a time from 8 am to 5 pm, like Friday at 3 pm."
    ),
    "record_as": "{weekday} {day} {month} at {time}. Say yes to send, or no to say another.",
    "when_weekend": "That day is a weekend. Please say a working day, Monday to Friday.",
    "when_holiday": "That day is a bank holiday. Please say another working day.",
    "when_future": "That day hasn't come yet. Please say a day up to today.",
    "when_hours": "That time is outside working hours. Please say a time from 8 am to 5 pm.",
    "not_sent": "Your answers couldn't be sent now. They are saved: finish the quiz on the quiz page later.",
    "kept": "Your answers are saved. Finish the quiz whenever you like.",
    "paused": "I'll pause the quiz here. Your answers so far are saved.",
    "quiz_waiting": "I'll wait here with the quiz. Say skip to keep listening, or press play when you're ready.",
    "connection_weak": (
        "The connection is weak, so I'll wait here with the quiz. "
        "Press play to try again, or say skip to keep listening."
    ),
    "quiz_on_page": "This quiz is taken on the quiz page. Carry on there when you stop.",
    "once_more": "Sorry, please say that once more.",
    "retake_how": (
        "Before you start: your recorded time is {time}. "
        "Say another attempt to count the longer of the two times, or add time to add this session to it."
    ),
    "retake_no_time": "I couldn't read your recorded time, so retake this quiz on the quiz page.",
    "retake_later": "No problem. You can retake it from the quiz page.",
    "retake_not_started": "The new attempt couldn't start now. Retake it from the quiz page.",
}

WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December"]


def spoken_clock(hour, minute):
    """A time as it is said: "3 pm", "10:30 am", "12 pm"."""
    suffix = "am" if hour < 12 else "pm"
    twelve = hour % 12 or 12
    return f"{twelve} {suffix}" if minute == 0 else f"{twelve}:{minute:02d} {suffix}"


def spoken_duration(hours, minutes):
    """A duration as it is said: "1 hour and 5 minutes", "25 minutes"."""
    def unit(n, word):
        return f"{n} {word}{'' if n == 1 else 's'}"
    if hours == 0 and minutes == 0:
        return "less than a minute"
    if hours == 0:
        return unit(minutes, "minute")
    return unit(hours, "hour") if minutes == 0 else f"{unit(hours, 'hour')} and {unit(minutes, 'minute')}"


class ClipRefused(ValueError):
    """The clip asked for is not one the server speaks."""


def clean_text(value):
    """A question or option as it is read: no HTML, no extra spaces."""
    text = html.unescape(re.sub(r"<[^>]+>", " ", str(value or "")))
    return " ".join(text.split())[:MAX_TEXT_CHARS]


def _int(args, key, low, high):
    value = args.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ClipRefused(f"{key} must be a whole number from {low} to {high}.")
    return value


def _letters(value):
    # Keep separators valid, but never silently drop an out-of-range choice.
    letters = re.findall(r"[A-Z]", str(value or "").upper())
    if (not 1 <= len(letters) <= len(LETTERS)
            or len(set(letters)) != len(letters)
            or any(c not in LETTERS for c in letters)):
        raise ClipRefused(f"letter must be {LETTERS[0]} to {LETTERS[-1]}.")
    return letters


def first_name(account):
    name = " ".join(str(getattr(account, "display_name", "") or "").split())
    first = name.split(" ")[0] if name else ""
    # Letters, an apostrophe or a hyphen only (a name, not a sentence).
    return first[:40] if re.fullmatch(r"[^\W\d_][\w'\-]*", first or "") else ""


def phrase_text(key, args, *, name="", quiz_title=None, question_count=None):
    """The words of a fixed line; ``ClipRefused`` for anything else."""
    if key not in PHRASES:
        raise ClipRefused("Unknown phrase.")
    args = args if isinstance(args, dict) else {}
    template = PHRASES[key]
    if key == "welcome":
        week = args.get("week")
        week_line = (
            f"Here is week {_int(args, 'week', 1, 99)}." if week is not None else "Here is this week's learning."
        )
        return template.format(name=f" {name}" if name else "", week=week_line)
    if key in ("welcome_back", "week_done"):
        return template.format(name=f", {name}" if name else "")
    if key in ("quiz_time", "quiz_intro", "quiz_retake_time"):
        if not quiz_title:
            raise ClipRefused("quizId is needed.")
        count = question_count or 0
        count_line = "One question." if count == 1 else f"{count} questions."
        if key == "quiz_retake_time":
            percent = args.get("percent")
            score = (
                "You have not passed it yet." if percent is None
                else f"Last time you scored {_int(args, 'percent', 0, 100)} percent, not passed yet."
            )
            return template.format(title=quiz_title, score=score)
        return template.format(title=quiz_title, count=count_line)
    if key == "quiz_resume":
        if not quiz_title:
            raise ClipRefused("quizId is needed.")
        total = _int(args, "total", 1, 100)
        return template.format(title=quiz_title, done=_int(args, "done", 1, total), total=total)
    if key == "record_as":
        weekday = _int(args, "weekday", 1, 5)
        month = _int(args, "month", 1, 12)
        return template.format(
            weekday=WEEKDAYS[weekday - 1], day=_int(args, "day", 1, 31), month=MONTHS[month - 1],
            time=spoken_clock(_int(args, "hour", 8, 16), _int(args, "minute", 0, 59)),
        )
    if key == "retake_how":
        return template.format(time=spoken_duration(_int(args, "hours", 0, 99), _int(args, "minutes", 0, 59)))
    if key == "question_of":
        total = _int(args, "total", 1, 100)
        return template.format(at=_int(args, "at", 1, total), total=total)

    # The phone still identifies choices by letter in either style.
    numbered = args.get("style") == "number"
    option_words = NUMBERED_OPTIONS if numbered else OPTION_WORDS
    if key == "option":
        letter = _letters(args.get("letter"))[0]
        word = f"Option {LETTERS.index(letter) + 1}" if numbered else OPTION_WORDS[letter]
        return template.format(word=word)
    if key == "say_option":
        count = _int(args, "count", 1, len(LETTERS))
        words = [option_words[c] for c in LETTERS[:count]]
        options = words[0] if count == 1 else f"{', '.join(words[:-1])} or {words[-1]}"
        return template.format(options=options)
    if key == "say_options_multiple":
        return template.format(example="option one and option three" if numbered else "option A and option C")
    if key == "you_chose":
        words = [option_words[c] for c in _letters(args.get("letters"))]
        said = words[0] if len(words) == 1 else f"{', '.join(words[:-1])} and {words[-1]}"
        return template.format(letters=said)
    if key == "skipped_left":
        count = _int(args, "count", 1, 50)
        noun, pronoun = ("question", "it") if count == 1 else ("questions", "them")
        return template.format(count=count, noun=noun, pronoun=pronoun)
    if key in ("passed", "not_passed"):
        return template.format(percent=_int(args, "percent", 0, 100))
    return template


def clip_text(spec, *, account, fetch_quiz):
    """The words for one requested clip, built on the server."""
    if not isinstance(spec, dict):
        raise ClipRefused("Each clip is an object.")
    quiz = None
    quiz_id = spec.get("quizId")
    if quiz_id is not None:
        if isinstance(quiz_id, bool) or not isinstance(quiz_id, int) or quiz_id <= 0:
            raise ClipRefused("quizId must be a quiz id.")
        quiz = fetch_quiz(quiz_id)
        if quiz is None:
            raise ClipRefused("Quiz not found.")
    if "phrase" in spec:
        return phrase_text(
            spec.get("phrase"),
            spec.get("args"),
            name=first_name(account),
            quiz_title=clean_text(quiz["title"]) if quiz else None,
            question_count=len(quiz.get("questions") or []) if quiz else None,
        )
    if quiz is None:
        raise ClipRefused("quizId is needed.")
    for question in quiz.get("questions") or []:
        if spec.get("questionId") is not None and question.get("id") == spec.get("questionId"):
            return clean_text(question.get("text"))
        for answer in question.get("answers") or []:
            if spec.get("answerId") is not None and answer.get("id") == spec.get("answerId"):
                return clean_text(answer.get("text"))
    raise ClipRefused("No such question or option in this quiz.")


def clip_key(text, model=MODEL, voice=VOICE):
    digest = hashlib.sha256(f"{VERSION}|{model}|{voice}|{text}".encode("utf-8")).hexdigest()
    return f"voice-speak/v{VERSION}/{voice}/{digest}.wav"


def pcm_to_wav(pcm, rate=SAMPLE_RATE):
    out = io.BytesIO()
    with wave.open(out, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(pcm)
    return out.getvalue()


NUMBER_WORDS = {word: str(i) for i, word in enumerate(NUMBER_NAMES)}


def _words(text):
    """The words of [text] for comparing: lower case, numbers as digits."""
    text = re.sub(r"(\d+)", lambda m: f" {m.group(1)} ", str(text or "").lower())
    return [NUMBER_WORDS.get(w, w) for w in re.findall(r"[a-z0-9]+", text.replace("'", ""))]


def spoken_matches(text, transcript, threshold=0.92):
    """The model read [text] (by its own transcript), word for word or close."""
    said, wanted = _words(transcript), _words(text)
    if not wanted:
        return False
    return difflib.SequenceMatcher(None, wanted, said).ratio() >= threshold


async def _generate(session, text, safety_id):
    """One Realtime session: the text read aloud, as 24 kHz PCM, and the
    model's own transcript of what it said."""
    url = f"wss://api.openai.com/v1/realtime?model={MODEL}"
    headers = {"Authorization": f"Bearer {settings.OPENAI_API_KEY}", "OpenAI-Safety-Identifier": safety_id}
    audio, transcript = bytearray(), ""
    async with session.ws_connect(url, headers=headers, heartbeat=None, max_msg_size=0) as ws:
        await ws.send_json({
            "type": "session.update",
            "session": {
                "type": "realtime",
                "output_modalities": ["audio"],
                "audio": {"output": {"voice": VOICE, "format": {"type": "audio/pcm", "rate": SAMPLE_RATE}}},
            },
        })
        await ws.send_json({
            "type": "response.create",
            "response": {
                "conversation": "none",
                "input": [],
                "output_modalities": ["audio"],
                "instructions": INSTRUCTIONS + text,
            },
        })
        async for message in ws:
            if message.type != aiohttp.WSMsgType.TEXT:
                break
            event = json.loads(message.data)
            kind = event.get("type")
            if kind == "response.output_audio.delta":
                audio += base64.b64decode(event.get("delta") or "")
            elif kind == "response.output_audio_transcript.done":
                transcript = event.get("transcript") or ""
            elif kind == "error":
                raise RuntimeError((event.get("error") or {}).get("code") or "realtime_error")
            elif kind == "response.done":
                break
    return bytes(audio), transcript


async def _generate_checked(session, text, safety_id, tries=3):
    """The clip as WAV once its transcript matches the text; None if never."""
    for attempt in range(tries):
        try:
            pcm, transcript = await asyncio.wait_for(_generate(session, text, safety_id), GENERATION_SECONDS)
        except Exception as exc:  # noqa: BLE001 - one clip failing never fails the rest
            logger.warning("Voice speak: generation failed (try %s): %s", attempt + 1, type(exc).__name__)
            continue
        if pcm and spoken_matches(text, transcript):
            return pcm_to_wav(pcm)
        logger.info("Voice speak: transcript differed (try %s, chars=%s)", attempt + 1, len(text))
    return None


async def _generate_all(texts, safety_id):
    limit = asyncio.Semaphore(PARALLEL)
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=GENERATION_SECONDS * 2)) as session:

        async def one(text):
            async with limit:
                return await _generate_checked(session, text, safety_id)

        return await asyncio.gather(*(one(t) for t in texts))


def generate_clips(texts, safety_id):
    """``texts`` read aloud, in parallel: WAV bytes, or None for each."""
    return asyncio.run(_generate_all(texts, safety_id))


def _container():
    return settings.AZURE_MATERIALS_CONTAINER


def _stored(blob_name):
    """True when the clip is already kept (remembered in the cache too)."""
    memo = f"voice-speak:have:{blob_name}"
    try:
        if cache.get(memo):
            return True
    except Exception:  # noqa: BLE001
        pass
    from .evidence_storage import blob_exists

    try:
        found = blob_exists(_container(), blob_name)
    except Exception:  # noqa: BLE001 - storage busy: generate it again
        return False
    if found:
        _remember(memo)
    return found


def _remember(memo):
    try:
        cache.set(memo, 1, timeout=30 * 24 * 3600)
    except Exception:  # noqa: BLE001
        pass


def _store(blob_name, data):
    from .evidence_storage import upload_blob

    upload_blob(io.BytesIO(data), _container(), blob_name, "audio/wav", max_concurrency=1)
    _remember(f"voice-speak:have:{blob_name}")


def _read_url(blob_name):
    from .evidence_storage import get_read_sas

    return get_read_sas(_container(), blob_name, content_type="audio/wav", ttl_minutes=60)


def _fetch_quiz(quiz_id):
    from .quizzes import _fetch_quiz as fetch

    return fetch(quiz_id)


def _who(request):
    account = getattr(request, "login_account", None)
    account_id = getattr(account, "id", None)
    return (f"a{account_id}", account) if account_id is not None else (None, None)


@csrf_exempt
@require_POST
def speak_clips(request):
    who, account = _who(request)
    if who is None:
        return _error("Please sign in.", 401, "unauthenticated")
    if not settings.OPENAI_API_KEY:
        return _error("Spoken clips are not configured.", 503, "openai_not_configured")
    try:
        body = json.loads(request.body or b"{}")
    except (ValueError, UnicodeDecodeError):
        return _error("The request is not valid JSON.", 400, "invalid_json")
    specs = body.get("clips") if isinstance(body, dict) else None
    if not isinstance(specs, list) or not specs:
        return _error("No clips were asked for.", 400, "missing_clips")
    if len(specs) > MAX_CLIPS:
        return _error(f"At most {MAX_CLIPS} clips at once.", 400, "too_many_clips")

    quizzes = {}

    def fetch_quiz(quiz_id):
        if quiz_id not in quizzes:
            quizzes[quiz_id] = _fetch_quiz(quiz_id)
        return quizzes[quiz_id]

    texts = []
    for spec in specs:
        try:
            texts.append(clip_text(spec, account=account, fetch_quiz=fetch_quiz))
        except ClipRefused as exc:
            texts.append(exc)
        except Exception:  # noqa: BLE001 - a database error refuses that clip only
            logger.exception("Voice speak: could not build a clip")
            texts.append(ClipRefused("This clip is unavailable."))

    keys = {t: clip_key(t) for t in texts if isinstance(t, str) and t}
    missing = sorted({t for t, key in keys.items() if not _stored(key)})
    made = {}
    if missing:
        safety_id = hashlib.sha256(f"kbc-learner:{who}".encode()).hexdigest()
        for text, wav in zip(missing, generate_clips(missing, safety_id)):
            if wav is None:
                continue
            try:
                _store(keys[text], wav)
                made[text] = True
            except Exception:  # noqa: BLE001
                logger.exception("Voice speak: could not store a clip")

    clips = []
    for text in texts:
        if isinstance(text, ClipRefused):
            clips.append({"error": str(text), "code": "clip_refused"})
        elif not text:
            clips.append({"error": "Nothing to say.", "code": "clip_refused"})
        elif text in missing and text not in made:
            clips.append({"text": text, "error": "The clip could not be made now.", "code": "clip_unavailable"})
        else:
            clips.append({"text": text, "url": _read_url(keys[text]), "new": text in made})
    logger.info("Voice speak: clips=%s new=%s", len(clips), len(made))
    return JsonResponse({"voice": VOICE, "clips": clips})
