"""Worker-only extraction through verified native curriculum storage."""
import io
import re
import zipfile
from importlib.metadata import version
from .catalog import storage_path, withheld
from .text import CHUNKER, NORMALIZER, canonical, chunks, digest, excluded, normalize


class NeedsReview(ValueError):
    pass


class _TextLayerPage:
    """Preserve text/layout and image-only detection without decoding image bytes."""
    def __init__(self, page):
        self.page = page

    def __getattr__(self, name):
        return getattr(self.page, name)

    def get_text(self, kind):
        import fitz
        return self.page.get_text(kind, flags=fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES)


def recipe(scope):
    versions = {name: version(name) for name in ('PyMuPDF', 'python-pptx', 'tiktoken')}
    return digest(canonical([versions, NORMALIZER, CHUNKER, scope])), canonical(versions)


class NativeFiles:
    def stamp(self, source):
        from curriculum_api import upload_storage
        if digest(source['key']).hex() in withheld() or source.get('rejected'):
            raise NeedsReview('withheld_source')
        stamp = upload_storage.content_stamp(source['key'])
        if not stamp:
            raise NeedsReview('storage_identity_unavailable')
        return stamp

    def read(self, source):
        from curriculum_api import upload_storage
        from learner_api.reading_document_identity import verified_pdf_version
        self.stamp(source)
        path = source['key']
        if storage_path(upload_storage.UPLOAD_URL_PREFIX + path.split('/', 1)[1]) != path:
            raise NeedsReview('invalid_native_identity')
        expected = source.get('expected') or []
        if any(not re.fullmatch('[0-9a-f]{64}', value) for value in expected):
            raise NeedsReview('invalid_checksum')
        notebook_version = None
        if source.get('embedded'):
            selector = upload_storage.UPLOAD_URL_PREFIX + path.split('/', 1)[1]
            notebook_version = verified_pdf_version(source['reading'], selector)
            if not notebook_version:
                raise NeedsReview('document_resolver_declined')
        opened = upload_storage.open_stream(path, length=100 * 1024 * 1024 + 1)
        if not opened:
            raise NeedsReview('missing_document')
        stream, size, _ = opened
        try:
            if size > 100 * 1024 * 1024:
                raise NeedsReview('audit_size_limit')
            raw = bytearray()
            for part in stream:
                raw.extend(part)
                if len(raw) > 100 * 1024 * 1024:
                    raise NeedsReview('audit_size_limit')
            if len(raw) != size or not raw:
                raise NeedsReview('incomplete_document')
        finally:
            if hasattr(stream, 'close'):
                stream.close()
        raw = bytes(raw)
        actual = digest(raw).hex()
        if any(value != actual for value in expected):
            raise NeedsReview('checksum_mismatch')
        if path.lower().endswith('.pdf') and not raw.startswith(b'%PDF-'):
            raise NeedsReview('invalid_pdf')
        if notebook_version and notebook_version not in (actual, digest(f'reading-document:v1\n{path}\n{actual}').hex()):
            raise NeedsReview('document_resolver_drift')
        return raw


def sections(raw, source, scope, heartbeat=lambda: None):
    """Only approved physical pages/slides are parsed. No OCR/notes/conversion."""
    if source['resolver'] == 'inline':
        yield dict(section_path=source['field'], page_start=None, page_end=None,
            locator_kind='field', printed_label=None, text=normalize(source['value'], html=True), status='text')
        return
    def wanted(number, section):
        return any(s['section'] == section and s['page_start'] <= number <= s['page_end'] for s in scope['spans'])
    if source['key'].lower().endswith('.pdf'):
        from knowledge_base.extract import open_pdf, extract_page
        with open_pdf(raw) as document:
            if any(span['page_end'] > len(document) for span in scope['spans']):
                raise NeedsReview('page_scope_out_of_bounds')
            for number in range(1, len(document) + 1):
                if not wanted(number, 'pdf'):
                    continue
                heartbeat()
                page = extract_page(_TextLayerPage(document[number - 1]), number)
                yield dict(section_path='pdf', page_start=number, page_end=number, locator_kind='pdf_page',
                    printed_label=page.printed_label, text=normalize(page.text), status=page.status)
    else:
        from pptx import Presentation
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            if sum(entry.file_size for entry in archive.infolist()) > 200 * 1024 * 1024 or len(archive.infolist()) > 10000:
                raise NeedsReview('expanded_file_limit')
        slides = Presentation(io.BytesIO(raw)).slides
        if any(span['page_end'] > len(slides) for span in scope['spans']):
            raise NeedsReview('page_scope_out_of_bounds')
        for number, slide in enumerate(slides, 1):
            if wanted(number, 'slide'):
                heartbeat()
                text = normalize('\n'.join(shape.text for shape in slide.shapes if shape.has_text_frame))
                yield dict(section_path='slide', page_start=number, page_end=number, locator_kind='slide',
                    printed_label=None, text=text, status='text' if text else 'no_text')


def extract(raw, source, scope, recipe_hash, heartbeat=lambda: None):
    result, coverage, seen = [], {}, set()
    raw_hash = digest(raw).hex()
    for section in sections(raw, source, scope, heartbeat):
        status = section.pop('status')
        coverage[status] = coverage.get(status, 0) + 1
        text = section.pop('text')
        if status != 'text' or excluded(text):
            if excluded(text):
                coverage['protected_or_contact'] = coverage.get('protected_or_contact', 0) + 1
            continue
        for span in scope['spans']:
            page = section['page_start']
            if span['section'] != section['section_path'] or (page is not None and not span['page_start'] <= page <= span['page_end']):
                continue
            for chunk in chunks(text[span['char_start']:span['char_end']]):
                chunk['char_start'] += span['char_start']
                chunk['char_end'] += span['char_start']
                key = digest(canonical([raw_hash, recipe_hash.hex(), section, chunk['char_start'], chunk['char_end'], chunk['text_sha256'].hex()]))
                if key in seen:
                    continue
                seen.add(key)
                result.append(dict(section, **chunk, stable_occurrence_sha256=key,
                    reference_status='verified_section' if page is None else 'verified_physical'))
    if not result:
        raise NeedsReview('no_approved_extractable_text')
    return result, coverage
