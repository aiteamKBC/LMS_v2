"""Direct OpenAI SDK boundary; no provider-side conversation storage."""
import os


class ProviderUnavailable(Exception):
    def __init__(self, message, *, code='provider_unavailable'):
        super().__init__(message)
        self.code = code


def configured_client(*, async_mode=False):
    key, model = os.environ.get('STUDIO_AI_API_KEY'), os.environ.get('STUDIO_AI_MODEL')
    if not key or not model:
        raise ProviderUnavailable('Studio AI is not configured yet. Please try again later.')
    from openai import OpenAI, AsyncOpenAI
    return (AsyncOpenAI if async_mode else OpenAI)(api_key=key, timeout=20, max_retries=0), model
