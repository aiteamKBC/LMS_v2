"""Read-only curriculum adapters. No URL fetch, indexing, OCR or learner evidence."""
import io
import re
import zipfile
from html.parser import HTMLParser
from urllib.parse import unquote, urlsplit

MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_PAGES = 40
MAX_TEXT = 60000
SAFE_TYPES = frozenset({'reading', 'audio', 'podcast', 'video', 'powerpoint'})
TEXT_KEYS = ('readingContent', 'lessonContent', 'transcript')
RESOURCE_KEYS = ('resourceUrl', 'presentationUrl', 'uploadedFileUrl', 'fileUrl')


class TextOnly(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.hidden = [], []
    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        protected = re.search(r'answer|solution|grading|quiz', ' '.join(str(attributes.get(k) or '') for k in ('class', 'id', 'data-role')), re.I)
        invisible = 'hidden' in attributes or attributes.get('aria-hidden') == 'true' or re.search(r'display\s*:\s*none|visibility\s*:\s*hidden', attributes.get('style', ''), re.I)
        if self.hidden or protected or invisible or tag in {'script', 'style', 'iframe', 'object', 'form'}:
            if tag not in {'br', 'hr', 'img', 'input', 'meta', 'link', 'source', 'embed'}:
                self.hidden.append(tag)
        if not self.hidden and tag in {'p', 'div', 'br', 'li', 'h1', 'h2', 'h3', 'tr'}:
            self.parts.append('\n')
    def handle_endtag(self, tag):
        if self.hidden and tag == self.hidden[-1]:
            self.hidden.pop()
    def handle_data(self, value):
        if not self.hidden:
            self.parts.append(value)


def plain(value):
    if not isinstance(value, str):
        return ''
    parser = TextOnly()
    parser.feed(value[:MAX_TEXT])
    return '\n'.join(' '.join(line.split()) for line in ''.join(parser.parts).splitlines() if line.strip())


def normalized_settings(value):
    from learner_api.presentation_json import presentation_object
    direct = presentation_object(value)
    legacy = presentation_object(direct.get('legacySettings'), max_layers=2)
    return {**legacy, **{k: v for k, v in direct.items() if v is not None}}


def protected(title, settings):
    values = ' '.join(str(v or '') for v in (settings.get('source_content_type'), settings.get('sourceContentType'),
        settings.get('contentType'), settings.get('weeklyRole'))).replace('_', ' ').replace('-', ' ')
    return bool(re.search(r'\b(quiz|assessment|assignment|exam|solutions?|answer\s*key|model\s*answers?|marking|rubric)\b', values, re.I)
        or re.search(r'\b(quiz|assignment|exam|solutions?|answer\s*key|model\s*answers?|marking|rubric|assessment\s+(task|brief|solutions?))\b', str(title or ''), re.I))


def read_rows(account, kind, pk, context, component_ids):
    """Recheck canonical owner and unambiguous normalized assignment before content SQL."""
    from .context import authorize
    from curriculum_api.week_visibility import visible_child_sql, visible_week_sql
    from learner_api import canonical_learning
    from learner_api.module_placement_sql import current_module_sql
    authorize(account, kind, pk)
    owner = canonical_learning.require_profile(pk)
    if owner['learner_type'] != kind:
        return []
    # JSON construction never selects quiz definitions, answers, submissions or notes.
    keys = (*TEXT_KEYS, *RESOURCE_KEYS, 'source_content_type', 'contentType', 'weeklyRole')
    fields = ','.join(f"'{key}', left(c.settings_json->>'{key}',60000)" for key in keys)
    # Legacy settings can be encoded JSON strings; select only a bounded value for
    # local normalization, then immediately discard all non-allowlisted fields.
    rows = canonical_learning.query(f'''WITH owned AS (
        SELECT pc.curriculum_component_id AS id, min(pw.curriculum_week_id) AS week_id,
               min(pm.curriculum_module_id) AS module_id
        FROM "Learner".learner_training_plan_modules pm
        JOIN "Learner".learner_training_plan_weeks pw ON pw.plan_module_id=pm.id
        JOIN "Learner".learner_training_plan_components pc ON pc.plan_week_id=pw.id
        WHERE pm.learner_id=%s GROUP BY pc.curriculum_component_id HAVING count(*)=1
    ) SELECT c.id,c.type,c.title,left(c.description,60000) AS description,
        jsonb_build_object({fields}, 'legacySettings',
            CASE WHEN octet_length(c.settings_json->>'legacySettings')<=120000
                 THEN c.settings_json->'legacySettings' ELSE NULL END) AS settings
        FROM owned JOIN curriculum.components c ON c.id=owned.id
        JOIN curriculum.weeks w ON w.id=owned.week_id AND w.id=c.week_id
        JOIN curriculum.modules m ON m.module_catalogue_id=owned.module_id
          AND m.module_catalogue_id=c.module_catalogue_id AND w.module_catalogue_id=m.module_catalogue_id
        WHERE owned.module_id=%s AND owned.week_id=%s AND c.id=ANY(%s)
          AND c.type=ANY(%s) AND {visible_child_sql('c')} AND {visible_week_sql('w')}
          AND {current_module_sql('m')}
        ORDER BY c.display_order,c.id LIMIT 24''',
        [owner['id'], context['moduleId'], context.get('_physicalWeekId'), component_ids, list(SAFE_TYPES)])
    for row in rows:
        settings = normalized_settings(row['settings'])
        row['settings'] = {k: settings.get(k) for k in keys}
    return rows


def upload_path(url):
    """Only existing curriculum upload paths, never remote URLs or arbitrary files."""
    if not isinstance(url, str):
        return None
    try:
        parsed = urlsplit(url)
    except ValueError:
        return None
    prefix = '/curriculum_api/curriculum/uploads/'
    path = unquote(parsed.path)
    if parsed.scheme or parsed.netloc or parsed.query or parsed.fragment or not path.startswith(prefix):
        return None
    suffix = path[len(prefix):]
    if '\\' in suffix or '\x00' in suffix or ':' in suffix or any(p in ('', '.', '..') for p in suffix.split('/')):
        return None
    return suffix if suffix.lower().endswith(('.pdf', '.pptx')) else None


def read_upload(path):
    from curriculum_api import upload_storage
    from curriculum_api.catalogue.infrastructure.upload_paths import COMPONENT_UPLOAD_ROOT
    opened = upload_storage.open_stream(f'{COMPONENT_UPLOAD_ROOT}/{path}', length=MAX_FILE_BYTES + 1)
    if not opened:
        raise ValueError('missing_file')
    stream, size, _ = opened
    try:
        if size > MAX_FILE_BYTES:
            raise ValueError('file_size_limit')
        data = bytearray()
        for chunk in stream:
            data.extend(chunk)
            if len(data) > MAX_FILE_BYTES:
                raise ValueError('file_size_limit')
        if len(data) != size:
            raise ValueError('incomplete_file')
        return bytes(data)
    finally:
        if hasattr(stream, 'close'):
            stream.close()


def document_sections(data, extension):
    """Reuse existing local PDF extractor; slide text only, never speaker notes."""
    result, gaps = [], []
    if extension == 'pdf':
        from knowledge_base.extract import open_pdf, extract_page
        with open_pdf(data) as doc:
            for number in range(1, min(len(doc), MAX_PAGES) + 1):
                page = extract_page(doc.load_page(number - 1), number)
                reference = f'PDF page {number}' + (f' (printed {page.printed_label[:80]})' if page.printed_label else '')
                if page.status == 'text':
                    result.append((reference, page.text[:MAX_TEXT]))
                else:
                    gaps.append(f'page_{number}_{page.status}')
            if len(doc) > MAX_PAGES:
                gaps.append('page_limit')
    else:
        from pptx import Presentation
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if sum(item.file_size for item in archive.infolist()) > 20 * 1024 * 1024 or len(archive.infolist()) > 1000:
                raise ValueError('expanded_file_limit')
        slides = Presentation(io.BytesIO(data)).slides
        for number, slide in enumerate(slides, 1):
            if number > MAX_PAGES:
                gaps.append('slide_limit'); break
            text = '\n'.join(shape.text for shape in slide.shapes if shape.has_text_frame)
            if text.strip():
                result.append((f'Slide {number}', text[:MAX_TEXT]))
            else:
                gaps.append(f'slide_{number}_no_text')
    return result, gaps


def sections(row, allow_file=True):
    settings = normalized_settings(row.get('settings'))
    if row.get('type') not in SAFE_TYPES or protected(row.get('title'), settings):
        return [], ['protected_or_unsupported']
    result = []
    for key, label in [('description', 'Description'), ('readingContent', 'Reading'),
                       ('lessonContent', 'Lesson'), ('transcript', 'Transcript')]:
        text = plain(row.get(key) if key == 'description' else settings.get(key))
        if text:
            result.append((label, text))
    urls = list(dict.fromkeys(settings.get(k) for k in RESOURCE_KEYS if isinstance(settings.get(k), str) and settings.get(k)))
    path = next((p for url in urls if (p := upload_path(url))), None)
    gaps = []
    if path and allow_file:
        # The reviewed AI-08 withheld objects are also excluded in explicit
        # legacy fallback mode; a rollout switch must not bypass this block.
        from .knowledge.catalog import withheld
        from .knowledge.text import digest
        from curriculum_api.catalogue.infrastructure.upload_paths import COMPONENT_UPLOAD_ROOT
        if digest(f'{COMPONENT_UPLOAD_ROOT}/{path}').hex() in withheld():
            return result, ['withheld_document']
        try:
            extracted, gaps = document_sections(read_upload(path), path.rsplit('.', 1)[-1].lower())
            result.extend(extracted)
        except Exception:
            # Storage/parser errors can contain private paths; do not return/log them.
            gaps.append('document_unavailable_or_over_limit')
    elif urls:
        gaps.append('document_not_loaded')
    if not result:
        gaps.append('no_extractable_text')
    return result, gaps
