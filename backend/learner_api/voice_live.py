"""Live listening for the learner app's hands-free quiz.

``voice/answer/`` hears an answer after the learner has stopped speaking: the
app records, waits for silence, uploads, then waits for the text. The team
asked for the app to move on the moment the expected word is said ("start",
"Bravo"), so the app streams the microphone to OpenAI's realtime
transcription and reads the words as they arrive.

The app must never hold the OpenAI key. This endpoint asks OpenAI for a
short-lived client secret (OpenAI's own pattern for apps): it opens one
transcription session only, expires after ``SECRET_SECONDS``, and is handed to
the signed-in learner who asked for it. The key stays on the server.

Nothing is recorded here: no audio passes through the LMS, and the secret is
never logged.
"""
import hashlib
import logging

from django.conf import settings
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .reflection_ai import _error, _openai_client
from .voice_answer import expected_words

logger = logging.getLogger(__name__)

#: The live transcription model (OpenAI's recommended one for client sessions).
DEFAULT_MODEL = "gpt-live-transcribe"

#: How long the app has to open the session with the secret.
SECRET_SECONDS = 60

#: The audio the app streams: 16-bit PCM, mono, 24 kHz (the only rate allowed).
SAMPLE_RATE = 24000


def _who(request):
    account = getattr(request, "login_account", None)
    account_id = getattr(account, "id", None)
    return account_id


def safety_identifier(account_id):
    """A stable hash of the learner (OpenAI asks for one; no name or email)."""
    return hashlib.sha256(f"kbc-learner-{account_id}".encode("utf-8")).hexdigest()


def session_config(model, words):
    transcription = {"model": model, "language": "en"}
    if words:
        transcription["keywords"] = words
    return {
        "type": "transcription",
        "audio": {
            "input": {
                "format": {"type": "audio/pcm", "rate": SAMPLE_RATE},
                "noise_reduction": {"type": "near_field"},
                "transcription": transcription,
            },
        },
    }


@csrf_exempt
@require_POST
def live_session(request):
    account_id = _who(request)
    if account_id is None:
        return _error("Please sign in.", 401, "unauthenticated")
    if not settings.OPENAI_API_KEY:
        return _error("Voice answers are not configured.", 503, "openai_not_configured")
    client = _openai_client()
    if client is None:
        return _error("Voice answers are unavailable on the server.", 503, "openai_package_missing")

    model = getattr(settings, "OPENAI_LIVE_TRANSCRIPTION_MODEL", "") or DEFAULT_MODEL
    words = expected_words(request.POST.get("expected"))
    try:
        secret = client.realtime.client_secrets.create(
            session=session_config(model, words),
            expires_after={"anchor": "created_at", "seconds": SECRET_SECONDS},
            extra_headers={"OpenAI-Safety-Identifier": safety_identifier(account_id)},
        )
        value = getattr(secret, "value", None)
        expires_at = getattr(secret, "expires_at", None)
        if not isinstance(value, str) or not value or not isinstance(expires_at, int):
            raise ValueError("OpenAI returned no client secret")
    except Exception:
        # The secret is never logged; only that the request failed.
        logger.exception("Voice live session could not be opened")
        return _error("Live listening is unavailable right now.", 502, "voice_live_failed")
    logger.info("Voice live session opened: words=%s", len(words))
    response = JsonResponse({"secret": value, "expiresAt": expires_at, "model": model, "sampleRate": SAMPLE_RATE})
    response["Cache-Control"] = "no-store"
    return response
