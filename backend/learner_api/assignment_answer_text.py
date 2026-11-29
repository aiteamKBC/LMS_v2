"""Read an approved learner assignment answer for optional statement generation."""
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

from django.conf import settings
from django.db import connections

from .evidence_storage import download_blob_bytes


MAX_FILE_BYTES = 50 * 1024 * 1024
MAX_EXPANDED_BYTES = 100 * 1024 * 1024
MAX_TEXT_CHARS = 100_000
MAX_PDF_PAGES = 100
MAX_OCR_PIXELS = 8_000_000


def _format_pdf_text(text):
    """Join visual line wraps while keeping visible paragraph and list breaks."""
    lines = [re.sub(r'[ \t\u00a0]+', ' ', line).strip() for line in text.splitlines()]
    widths = sorted(len(line) for line in lines if line)
    printed_width = widths[(len(widths) * 3) // 4] if widths else 0

    def heading(line):
        words = re.findall(r'[A-Za-z][A-Za-z-]*', line)
        if not words or len(line) > 60 or len(words) > 8 or line.endswith(('.', ',', ';')):
            return False
        return line.isupper() or sum(word[0].isupper() for word in words) / len(words) >= 0.7

    result = []
    previous_line = ''
    for line in lines:
        if not line:
            if result and result[-1]:
                result.append('')
            previous_line = ''
            continue
        if not result or not result[-1]:
            result.append(line)
            previous_line = line
            continue
        list_item = bool(re.match(r'^(?:[-•*]|\d+[.)])\s+', line))
        paragraph_end = previous_line.endswith(('.', '!', '?')) and len(previous_line) < printed_width * 0.7
        if list_item or heading(line) or heading(previous_line) or previous_line.endswith(':') or paragraph_end:
            result.append(line)
        else:
            separator = '' if previous_line.endswith('-') and line[0].islower() else ' '
            result[-1] = f'{result[-1]}{separator}{line}'
        previous_line = line
    return '\n'.join(result).strip()


class AnswerTextError(Exception):
    """A file cannot be used as source text for learning statements."""

    def __init__(self, message, status=422):
        super().__init__(message)
        self.status = status


def _libreoffice_binary():
    configured = os.environ.get('KBC_LIBREOFFICE_BINARY', '').strip()
    if configured:
        return configured
    found = shutil.which('soffice') or shutil.which('libreoffice')
    if found:
        return found
    windows_binary = Path(r'C:\Program Files\LibreOffice\program\soffice.exe')
    if sys.platform == 'win32' and windows_binary.is_file():
        return str(windows_binary)
    return None


def _convert_doc_to_docx(data):
    binary = _libreoffice_binary()
    if not binary:
        raise AnswerTextError('Reading older DOC files requires LibreOffice on the server.', 503)
    with tempfile.TemporaryDirectory(prefix='assignment-doc-') as directory:
        root = Path(directory)
        source = root / 'answer.doc'
        source.write_bytes(data)
        profile = root / 'profile'
        try:
            subprocess.run(
                [binary, f'-env:UserInstallation={profile.as_uri()}', '--headless', '--norestore',
                 '--convert-to', 'docx', '--outdir', str(root), str(source)],
                check=True, capture_output=True, timeout=60,
            )
            target = root / 'answer.docx'
            if not target.is_file() or target.stat().st_size > MAX_FILE_BYTES:
                raise AnswerTextError('The DOC file could not be converted for reading.')
            return target.read_bytes()
        except (OSError, subprocess.SubprocessError) as exc:
            raise AnswerTextError('The DOC file could not be converted for reading.') from exc


def _ocr_pdf_page(document, page_number, engine):
    """Recognise one image-only page without sending learner work to a service."""
    import pymupdf

    page = document[page_number]
    page_area = page.rect.width * page.rect.height
    if page_area <= 0 or page_area > MAX_OCR_PIXELS:
        raise AnswerTextError('A scanned PDF page is too large to read safely.')
    dpi = min(150, int(72 * (MAX_OCR_PIXELS / page_area) ** 0.5))
    pixmap = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csRGB, alpha=False)
    if pixmap.width * pixmap.height > MAX_OCR_PIXELS:
        raise AnswerTextError('A scanned PDF page is too large to read safely.')
    result = engine(pixmap.tobytes('png'))
    return '\n'.join(result.txts or ())


def extract_answer_text(data, filename):
    """Extract bounded text; the original answer file is never changed."""
    if not data or len(data) > MAX_FILE_BYTES:
        raise AnswerTextError('The answer file is empty or exceeds 50 MB.')
    suffix = Path(filename).suffix.lower()
    try:
        if suffix == '.pdf':
            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(data))
            if len(reader.pages) > MAX_PDF_PAGES:
                raise AnswerTextError('The PDF has too many pages to read for learning statements.')
            parts = []
            total = 0
            ocr_document = None
            ocr_engine = None
            try:
                for page_number, page in enumerate(reader.pages):
                    content = page.get_contents()
                    if content is not None and len(content.get_data()) > MAX_EXPANDED_BYTES:
                        raise AnswerTextError('A PDF page is too large to read safely.')
                    part = page.extract_text() or ''
                    if len(part.split()) < 10:
                        if ocr_document is None:
                            import pymupdf
                            from rapidocr import RapidOCR

                            ocr_document = pymupdf.open(stream=data, filetype='pdf')
                            ocr_engine = RapidOCR()
                        scanned = _ocr_pdf_page(ocr_document, page_number, ocr_engine)
                        if len(scanned.split()) > len(part.split()):
                            part = scanned
                    total += len(part)
                    if total > MAX_TEXT_CHARS:
                        raise AnswerTextError('The answer text is too long for learning statement generation.')
                    parts.append(_format_pdf_text(part))
            finally:
                if ocr_document is not None:
                    ocr_document.close()
            answer = '\n\n'.join(parts)
        elif suffix in {'.docx', '.doc'}:
            if suffix == '.doc':
                data = _convert_doc_to_docx(data)
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                if sum(member.file_size for member in archive.infolist()) > MAX_EXPANDED_BYTES:
                    raise AnswerTextError('The Word file is too large to read safely.')
            from docx import Document

            document = Document(io.BytesIO(data))
            parts = []
            numbered_item = 0
            for paragraph in document.paragraphs:
                content = paragraph.text.strip()
                if not content:
                    continue
                style = paragraph.style.name.lower() if paragraph.style else ''
                if style.startswith('list number'):
                    numbered_item += 1
                    content = f'{numbered_item}. {content}'
                elif style.startswith('list '):
                    numbered_item = 0
                    content = f'- {content}'
                else:
                    numbered_item = 0
                parts.append(content)
            answer = '\n\n'.join(parts)
            for table in document.tables:
                rows = [' | '.join(cell.text.strip() for cell in row.cells) for row in table.rows]
                answer = '\n\n'.join(part for part in (answer, '\n'.join(rows)) if part)
            if len(answer) > MAX_TEXT_CHARS:
                raise AnswerTextError('The answer text is too long for learning statement generation.')
        else:
            raise AnswerTextError('Choose a PDF or Word answer file.', 400)
    except AnswerTextError:
        raise
    except ImportError as exc:
        message = ('Scanned PDF reading is unavailable on the server. Please contact support.' if suffix == '.pdf'
                   else 'Word reading is unavailable on the server. Please contact support.')
        raise AnswerTextError(message, 503) from exc
    except Exception as exc:
        raise AnswerTextError('The answer file could not be read. Try another file or write the statements yourself.') from exc
    answer = answer.replace('\x00', '').strip()
    if not answer:
        if suffix == '.pdf':
            raise AnswerTextError('No readable text was found, even after scanning the PDF pages. Try a clearer file or write the statements yourself.')
        raise AnswerTextError('No readable text was found in the Word file. Try another file or write the statements yourself.')
    return answer


def read_assignment_answer_file(kind, learner_id, activity_id, file_id):
    """Load only an approved file owned by this learner and assignment."""
    if not all(isinstance(value, str) and value.strip() for value in (kind, learner_id, activity_id, file_id)):
        raise AnswerTextError('Invalid answer file selection.', 400)
    with connections['enrolment'].cursor() as cur:
        cur.execute(
            'SELECT container, blob_name, original_filename FROM "Learner"."evidence_files" '
            "WHERE id::text = %s AND learner_kind = %s AND learner_id = %s AND section_ref = %s "
            "AND status = 'approved' AND size_bytes > 0 AND size_bytes <= %s",
            [file_id, kind, learner_id, activity_id, MAX_FILE_BYTES],
        )
        row = cur.fetchone()
    if not row or row[0] != settings.AZURE_APPROVED_CONTAINER:
        raise AnswerTextError('This assignment answer file is unavailable.', 404)
    if Path(row[2]).suffix.lower() not in {'.pdf', '.doc', '.docx'}:
        raise AnswerTextError('Choose a PDF or Word answer file.', 400)
    data = download_blob_bytes(row[0], row[1], max_bytes=MAX_FILE_BYTES)
    return extract_answer_text(data, row[2])
