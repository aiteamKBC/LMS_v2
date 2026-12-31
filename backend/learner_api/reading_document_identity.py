"""Notebook identity verified against environment-local curriculum file bytes.

No storage writes, URL fetches, invented versions or changes to the shared file
server. Unknown documents remain unsupported. Verify again on every
notebook request, including PUT, rather than caching a mutable path as identity.
"""
from azure.core.exceptions import AzureError
import hashlib
import re
from html.parser import HTMLParser
from urllib.parse import unquote, urlsplit

from curriculum_api import upload_storage
from curriculum_api.catalogue.infrastructure.upload_paths import COMPONENT_UPLOAD_ROOT


def embedded_curriculum_pdf_path(value):
    """Recognise an authored storage reference without ever fetching its host.

    Only the known historical LMS origin or the native upload route is accepted.
    Decode once and reject ambiguous/traversing paths before storage resolution.
    """
    if not isinstance(value, str):
        return None
    text = value.strip()
    prefix = upload_storage.UPLOAD_URL_PREFIX
    origin = 'https://lms.kentbusinesscollege.org'
    if not (text.startswith(prefix) or text.startswith(origin + prefix)):
        return None
    path = text.removeprefix(origin).split('#', 1)[0]
    decoded = unquote(path)
    suffix = decoded[len(prefix):]
    if ('?' in decoded or re.search(r'[\\\x00-\x1f%]', decoded)
            or not suffix.lower().endswith('.pdf')
            or any(part in {'', '.', '..'} for part in suffix.split('/'))):
        return None
    return f'{COMPONENT_UPLOAD_ROOT}/{suffix}'


class _DocumentLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []
        self.embedded = False
        self.embeds = []

    def handle_starttag(self, tag, attrs):
        if tag.lower() in {'iframe', 'embed', 'object'}:
            self.embedded = True
            self.embeds.append(dict(attrs).get('data' if tag.lower() == 'object' else 'src') or '')
        if tag.lower() == 'a':
            url = dict(attrs).get('href') or ''
            if re.search(r'\.(?:pdf|docx?|pptx?|xlsx?)(?:[?#]|$)', url, re.I):
                self.links.append(url)


def _embedded_pdf_version(reading, links, document=None):
    paths = list(dict.fromkeys(filter(None, (embedded_curriculum_pdf_path(url) for url in links.embeds))))
    # A selector is only a reference into the already authorised component,
    # never permission to read an arbitrary storage object.
    path = embedded_curriculum_pdf_path(document) if document else paths[0] if len(paths) == 1 else None
    if not path or path not in paths:
        return None
    resource = reading.get('resourceUrl')
    if resource and embedded_curriculum_pdf_path(resource) not in paths:
        return None
    sources = reading.get('notebookSourceFiles') or []
    if not isinstance(sources, list) or any(not isinstance(source, dict) for source in sources):
        return None
    # Imported files keep their original basename after a storage prefix. This
    # only associates metadata; the full bytes must still match its checksum.
    expected = []
    for source in sources:
        source_url = source.get('url') or ''
        if not isinstance(source_url, str):
            return None
        try:
            basename = unquote(urlsplit(source_url).path).rsplit('/', 1)[-1]
        except ValueError:
            return None
        if (embedded_curriculum_pdf_path(source_url) == path
                or (basename.lower().endswith('.pdf') and
                    (path.rsplit('/', 1)[-1] == basename or path.endswith('-' + basename)))):
            checksum = source.get('sha256')
            if checksum is not None:
                if not isinstance(checksum, str) or not re.fullmatch(r'[0-9a-f]{64}', checksum):
                    return None
                expected.append(checksum)
    try:
        opened = upload_storage.open_stream(path)
        if not opened:
            return None
        chunks, size, _mime = opened
        digest, count, header = hashlib.sha256(), 0, b''
        try:
            for chunk in chunks:
                header = (header + chunk)[:5] if len(header) < 5 else header
                count += len(chunk)
                digest.update(chunk)
        finally:
            if hasattr(chunks, 'close'):
                chunks.close()
        checksum = digest.hexdigest()
        if count != size or header != b'%PDF-' or any(value != checksum for value in expected):
            return None
        # Retain historical single-file hashes. Multi-file notebooks have a
        # stable document identity even when two paths contain identical bytes.
        return hashlib.sha256(f'reading-document:v1\n{path}\n{checksum}'.encode()).hexdigest() if len(paths) > 1 else checksum
    except (OSError, AzureError):
        return None


def verified_pdf_version(reading, document=None):
    links = _DocumentLinks()
    links.feed(str(reading.get('contentHtml') or ''))
    if links.embedded:
        return _embedded_pdf_version(reading, links, document)
    if document:
        return None
    resource = reading.get('resourceUrl') or ''
    source_files = reading.get('notebookSourceFiles')
    source, expected = {}, None
    # Directly authored PDFs need not have importer metadata. Their complete
    # stored bytes still provide the version, as for single embedded PDFs.
    # If metadata exists, retain its checks rather than ignoring a conflict.
    if source_files is not None and source_files != []:
        if not isinstance(source_files, list) or len(source_files) != 1:
            return None
        source = source_files[0]
        if not isinstance(source, dict) or source.get('role') != 'primary_download':
            return None
        expected = source.get('sha256')
        if not isinstance(expected, str) or not re.fullmatch(r'[0-9a-f]{64}', expected):
            return None
        if not isinstance(source.get('url'), str):
            return None
    if not isinstance(resource, str):
        return None
    try:
        parsed = urlsplit(resource)
    except ValueError:
        return None
    if parsed.scheme or parsed.netloc or parsed.query or parsed.fragment:
        return None
    path = embedded_curriculum_pdf_path(resource)
    if not path:
        return None
    files = reading.get('files') or []
    if not isinstance(files, list) or any(not isinstance(item, dict) or item.get('url') != resource for item in files):
        return None
    if links.embedded or any(url not in {resource, source.get('url')} for url in links.links):
        return None
    try:
        opened = upload_storage.open_stream(path)
        if not opened:
            return None
        chunks, size, _mime = opened
        digest, count, header = hashlib.sha256(), 0, b''
        try:
            for chunk in chunks:
                header = (header + chunk)[:5] if len(header) < 5 else header
                count += len(chunk)
                digest.update(chunk)
        finally:
            if hasattr(chunks, 'close'):
                chunks.close()
        checksum = digest.hexdigest()
        if count != size or header != b'%PDF-' or (expected is not None and checksum != expected):
            return None
        return checksum
    except (OSError, AzureError):
        return None
