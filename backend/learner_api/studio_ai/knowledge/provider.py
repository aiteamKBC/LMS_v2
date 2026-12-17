"""Explicitly gated small-model boundary. Mocks never share an OpenAI profile."""
import math
from contextlib import nullcontext
from . import config
from .text import tokens


class ProviderDisabled(RuntimeError):
    pass


def validate_vectors(vectors, size, dimensions):
    if len(vectors) != size:
        raise ValueError('embedding_count')
    result = []
    for vector in vectors:
        if len(vector) != dimensions or any(not math.isfinite(v) for v in vector):
            raise ValueError('embedding_dimensions_or_values')
        norm = math.sqrt(sum(v*v for v in vector))
        if norm <= 0 or abs(norm - 1) > 0.01:
            raise ValueError('embedding_norm')
        result.append([v / norm for v in vector])
    return result


class OpenAIEmbeddings:
    provider = 'openai'
    model = 'text-embedding-3-small'

    def __init__(self, profile, *, client=None, compact=False):
        if profile['provider'] != self.provider or profile['model'] != self.model:
            raise ValueError('embedding_profile_mismatch')
        self.dims = profile['dimensions']
        self.revision = profile['model_revision']
        if self.dims not in (256,512,1024,1536) or not self.revision:
            raise ValueError('embedding_profile_mismatch')
        self.calls = 0
        self.client, self.compact = client, compact

    def embed(self, texts):
        if not (config.enabled('STUDIO_KNOWLEDGE_ALLOW_PAID') and config.enabled('STUDIO_AI_CONTENT_PROVIDER_ENABLED')):
            raise ProviderDisabled('embedding_calls_disabled')
        if not texts or len(texts) > 64 or any(not text or tokens(text) > 8192 for text in texts) or sum(map(tokens, texts)) > 50000:
            raise ValueError('embedding_batch_limit')
        from openai import OpenAI
        key = config.option('STUDIO_AI_API_KEY')
        if not key:
            raise ProviderDisabled('embedding_credentials_missing')
        with (nullcontext(self.client) if self.client is not None else OpenAI(api_key=key, timeout=15, max_retries=0)) as client:
            self.calls += 1
            response = client.embeddings.create(model=self.model, dimensions=self.dims,
                input=texts, **({} if self.compact else {'encoding_format':'float'}))
        items = sorted(response.data, key=lambda item: item.index)
        if [item.index for item in items] != list(range(len(texts))) or response.model != self.model:
            raise ValueError('embedding_response_identity')
        return validate_vectors([item.embedding for item in items], len(texts), self.dims), response.usage.total_tokens
