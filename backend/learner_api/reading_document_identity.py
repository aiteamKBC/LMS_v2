"""Notebook-only verification of an existing source checksum against served bytes.

No storage writes, URL fetches, invented versions or changes to the shared file
server. Unknown/multiple documents remain unsupported. Verify again on every
notebook request, including PUT, rather than caching a mutable path as identity.
"""
import hashlib
import re
from html.parser import HTMLParser
from urllib.parse import unquote, urlsplit

from curriculum_api import upload_storage
from curriculum_api.catalogue.infrastructure.upload_paths import COMPONENT_UPLOAD_ROOT


class _DocumentLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []
        self.embedded = False

    def handle_starttag(self, tag, attrs):
        if tag.lower() in {'iframe', 'embed', 'object'}:
            self.embedded = True
        if tag.lower() == 'a':
            url = dict(attrs).get('href') or ''
            if re.search(r'\.(?:pdf|docx?|pptx?|xlsx?)(?:[?#]|$)', url, re.I):
                self.links.append(url)


def verified_pdf_version(reading):
    resource = reading.get('resourceUrl') or ''
    source_files = reading.get('notebookSourceFiles')
    if not isinstance(source_files, list) or len(source_files) != 1:
        return None
    source = source_files[0]
    if not isinstance(source, dict) or source.get('role') != 'primary_download':
        return None
    expected = source.get('sha256')
    if not isinstance(expected, str) or not re.fullmatch(r'[0-9a-f]{64}', expected):
        return None
    if not isinstance(resource, str) or not isinstance(source.get('url'), str):
        return None
    try:
        parsed = urlsplit(resource)
    except ValueError:
        return None
    if parsed.scheme or parsed.netloc or parsed.query or parsed.fragment:
        return None
    path = unquote(parsed.path)
    prefix = upload_storage.UPLOAD_URL_PREFIX
    if not path.startswith(prefix) or not path.lower().endswith('.pdf'):
        return None
    suffix = path[len(prefix):]
    if '\\' in suffix or '\x00' in suffix or any(part in {'', '.', '..'} for part in suffix.split('/')):
        return None
    files = reading.get('files') or []
    if not isinstance(files, list) or any(not isinstance(item, dict) or item.get('url') != resource for item in files):
        return None
    links = _DocumentLinks()
    links.feed(str(reading.get('contentHtml') or ''))
    if links.embedded or any(url not in {resource, source.get('url')} for url in links.links):
        return None
    try:
        opened = upload_storage.open_stream(f'{COMPONENT_UPLOAD_ROOT}/{suffix}')
        if not opened:
            return None
        chunks, size, _mime = opened
        digest, count = hashlib.sha256(), 0
        try:
            for chunk in chunks:
                count += len(chunk)
                digest.update(chunk)
        finally:
            if hasattr(chunks, 'close'):
                chunks.close()
        return expected if count == size and count > 0 and digest.hexdigest() == expected else None
    except (OSError, upload_storage.UploadStorageReadError):
        return None
