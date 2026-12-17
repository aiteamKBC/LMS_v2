"""Versioned exact text identity; no network and no tokenizer approximation."""
import hashlib
import json
import re
from functools import lru_cache
from ..sources import TextOnly

NORMALIZER = 'visible-html-literal-files-v1'
CHUNKER = 'cl100k-600-90-boundaries-v1'
INPUT_RECIPE = hashlib.sha256(b'utf8-body-only-v1').digest()
PROTECTED = re.compile(r'\b(answer\s*key|model\s*answers?|assessment\s*solutions?|correct\s*answers?|marking\s*scheme)\b|^\s*(solutions?|answers?)\s*:?\s*$', re.I | re.M)
CONTACT = re.compile(r'\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b')


def digest(value):
    return hashlib.sha256(value if isinstance(value, bytes) else value.encode('utf-8')).digest()


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'))


@lru_cache(maxsize=1)
def encoding():
    import tiktoken
    # Deployment must pre-cache the public tokenizer table; no silent estimate.
    return tiktoken.get_encoding('cl100k_base')


def tokens(text):
    return len(encoding().encode(text, disallowed_special=()))


def normalize(value, *, html=False):
    if not isinstance(value, str):
        return ''
    if html:
        parser = TextOnly()
        parser.feed(value)
        value = ''.join(parser.parts)
    return '\n'.join(' '.join(line.split()) for line in value.splitlines() if line.strip())


def excluded(text):
    return bool(PROTECTED.search(text) or CONTACT.search(text))


def chunks(text):
    """Unicode-safe windows with exact normalized character offsets."""
    enc = encoding()
    ids = enc.encode(text, disallowed_special=())
    start = 0
    while start < len(ids):
        end = min(start + 600, len(ids))
        while end < len(ids):
            try:
                enc.decode_bytes(ids[start:end]).decode('utf-8')
                break
            except UnicodeDecodeError:
                end += 1
        value = enc.decode_bytes(ids[start:end]).decode('utf-8')
        offset = len(enc.decode_bytes(ids[:start]).decode('utf-8'))
        yield dict(text=value, text_sha256=digest(value), token_count=tokens(value),
                   char_start=offset, char_end=offset + len(value))
        if end == len(ids):
            return
        start = end - 90
        while True:
            try:
                enc.decode_bytes(ids[:start]).decode('utf-8')
                break
            except UnicodeDecodeError:
                start += 1


def scope_allows(scope, occurrence):
    """A whole chunk must fit an explicitly approved field/page/character range."""
    for span in scope.get('spans', []):
        if span['section'] != occurrence['section_path']:
            continue
        if occurrence['page_start'] is not None:
            if not (span.get('page_start', 0) <= occurrence['page_start']
                    and occurrence['page_end'] <= span.get('page_end', 0)):
                continue
        if span['char_start'] <= occurrence['char_start'] and occurrence['char_end'] <= span['char_end']:
            return True
    return False


def validate_scope(scope, *, file=False):
    if not isinstance(scope, dict) or set(scope) != {'spans'} or not isinstance(scope['spans'], list) or not scope['spans']:
        raise ValueError('explicit_scope_required')
    if len(scope['spans']) > 2000:
        raise ValueError('scope_limit')
    for span in scope['spans']:
        required = {'section', 'char_start', 'char_end'} | ({'page_start', 'page_end'} if file else set())
        if set(span) != required or not isinstance(span['section'], str) or not span['section']:
            raise ValueError('invalid_scope')
        if any(type(span[key]) is not int for key in required - {'section'}):
            raise ValueError('invalid_scope')
        if not 0 <= span['char_start'] < span['char_end']:
            raise ValueError('invalid_scope')
        if file and not 0 < span['page_start'] <= span['page_end'] <= 2000:
            raise ValueError('invalid_scope')
    return scope
