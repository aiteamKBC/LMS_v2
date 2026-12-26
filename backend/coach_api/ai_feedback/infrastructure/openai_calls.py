"""The configured OpenAI client and one completion call."""
import logging

from coach_api.ai_feedback.domain.draft_values import _s
from django.conf import settings

logger = logging.getLogger('coach_api.ai_marking')


def _openai_client():
    try:
        from openai import OpenAI, Timeout
    except ImportError:
        return None
    # A stalled AI reply ends with an error after 75 s (as in
    # learner_api.reflection_ai) instead of the library default of 10 minutes
    # per attempt. connect stays at the library's 5 s: a bare timeout=75 would
    # also raise it to 75 s. Retries keep the library default.
    return OpenAI(api_key=settings.OPENAI_API_KEY, timeout=Timeout(75, connect=5.0))


def _complete(system, user, max_tokens):
    """One model call. Raises RuntimeError with a coach-readable message."""
    client = _openai_client()
    if client is None:
        raise RuntimeError("The OpenAI client library is not installed on the server.")
    try:
        response = client.chat.completions.create(
            model=settings.OPENAI_MODEL,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            max_completion_tokens=max_tokens,
        )
    except Exception as exc:  # noqa: BLE001 - surfaced to the coach as one message
        logger.exception("AI marking generation failed")
        raise RuntimeError(f"The AI service could not be reached: {exc}") from exc
    text = _s(response.choices[0].message.content if response.choices else "")
    if not text:
        raise RuntimeError("The AI service returned an empty response. Try again.")
    return text
