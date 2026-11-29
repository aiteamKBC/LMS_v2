"""Document reading for assignment answer generation, with synthetic files."""
import io
from pathlib import Path
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase, override_settings
from docx import Document
import pymupdf
from reportlab.pdfgen import canvas

from .assignment_answer_text import (
    AnswerTextError, _convert_doc_to_docx, _format_pdf_text, extract_answer_text,
    read_assignment_answer_file,
)


def word_file():
    document = Document()
    document.add_paragraph('Knowledge learned from the assignment.')
    table = document.add_table(rows=1, cols=1)
    table.cell(0, 0).text = 'Skills practised at work.'
    result = io.BytesIO()
    document.save(result)
    return result.getvalue()


class AssignmentAnswerTextTests(SimpleTestCase):
    def test_reads_docx_paragraphs_and_tables(self):
        answer = extract_answer_text(word_file(), 'answer.docx')
        self.assertIn('Knowledge learned', answer)
        self.assertIn('Skills practised', answer)

    def test_reads_pdf_text(self):
        result = io.BytesIO()
        pdf = canvas.Canvas(result)
        pdf.drawString(50, 750, 'Synthetic PDF assignment answer')
        pdf.save()
        self.assertIn('Synthetic PDF assignment answer', extract_answer_text(result.getvalue(), 'answer.pdf'))

    def test_pdf_visual_wraps_join_without_losing_a_heading(self):
        result = io.BytesIO()
        pdf = canvas.Canvas(result)
        pdf.drawString(50, 750, 'Dr Emily Shaw')
        pdf.drawString(50, 730, 'Operations lead protects credibility and recognises uncertain experimental')
        pdf.drawString(50, 710, 'outcomes while documenting the decision and its evidence.')
        pdf.save()
        answer = extract_answer_text(result.getvalue(), 'answer.pdf')
        self.assertIn('Dr Emily Shaw\nOperations lead', answer)
        self.assertIn('uncertain experimental outcomes while documenting', answer)

    def test_pdf_lists_and_paragraph_breaks_remain_separate(self):
        text = 'Main Findings\n- First point explains the evidence and\nits outcome.\n- Second point follows.\n\nNext paragraph starts here.'
        self.assertEqual(_format_pdf_text(text),
                         'Main Findings\n- First point explains the evidence and its outcome.\n- Second point follows.\n\nNext paragraph starts here.')

    def test_pdf_sentences_on_full_lines_stay_in_one_paragraph(self):
        text = ('The project team reviewed the evidence before agreeing a decision.\n'
                'The next sentence continues the same paragraph across the page.\n\n'
                'A separate paragraph begins here.')
        self.assertEqual(_format_pdf_text(text),
                         'The project team reviewed the evidence before agreeing a decision. '
                         'The next sentence continues the same paragraph across the page.\n\n'
                         'A separate paragraph begins here.')

    def test_pdf_wrapped_word_keeps_its_hyphen(self):
        self.assertEqual(_format_pdf_text('The team prepared a shared inter-\nvention plan for review.'),
                         'The team prepared a shared inter-vention plan for review.')

    def test_docx_keeps_paragraphs_and_list_items_readable(self):
        document = Document()
        document.add_heading('Assignment findings', level=1)
        document.add_paragraph('The first explanation includes the findings.')
        document.add_paragraph('I checked the evidence.', style='List Bullet')
        document.add_paragraph('First numbered step.', style='List Number')
        document.add_paragraph('Second numbered step.', style='List Number')
        result = io.BytesIO()
        document.save(result)
        answer = extract_answer_text(result.getvalue(), 'answer.docx')
        self.assertIn('Assignment findings\n\nThe first explanation', answer)
        self.assertIn('\n\n- I checked the evidence.', answer)
        self.assertIn('\n\n1. First numbered step.\n\n2. Second numbered step.', answer)

    def test_doc_is_converted_before_python_docx_reads_it(self):
        with patch('learner_api.assignment_answer_text._convert_doc_to_docx', return_value=word_file()) as convert:
            self.assertIn('Knowledge learned', extract_answer_text(b'legacy Word bytes', 'answer.doc'))
        convert.assert_called_once_with(b'legacy Word bytes')

    def test_doc_conversion_reports_missing_libreoffice(self):
        with patch('learner_api.assignment_answer_text._libreoffice_binary', return_value=None):
            with self.assertRaisesRegex(AnswerTextError, 'requires LibreOffice'):
                _convert_doc_to_docx(b'legacy Word bytes')

    def test_doc_conversion_uses_private_headless_libreoffice_profile(self):
        def converted(command, **kwargs):
            self.assertIn('--headless', command)
            self.assertTrue(any(value.startswith('-env:UserInstallation=') for value in command))
            self.assertEqual(kwargs['timeout'], 60)
            Path(command[command.index('--outdir') + 1], 'answer.docx').write_bytes(word_file())

        with patch('learner_api.assignment_answer_text._libreoffice_binary', return_value='soffice'), \
             patch('learner_api.assignment_answer_text.subprocess.run', side_effect=converted):
            self.assertEqual(_convert_doc_to_docx(b'legacy Word bytes'), word_file())

    def test_reads_scanned_pdf_with_local_ocr(self):
        result = io.BytesIO()
        pdf = canvas.Canvas(result)
        pdf.setFont('Helvetica', 24)
        pdf.drawString(50, 700, 'Synthetic scanned assignment answer')
        pdf.save()
        with pymupdf.open(stream=result.getvalue(), filetype='pdf') as source:
            image = source[0].get_pixmap(dpi=180).tobytes('png')
            scanned = pymupdf.open()
            try:
                page = scanned.new_page(width=source[0].rect.width, height=source[0].rect.height)
                page.insert_image(page.rect, stream=image)
                answer = extract_answer_text(scanned.tobytes(), 'scan.pdf')
            finally:
                scanned.close()
        self.assertIn('Synthetic scanned assignment answer', answer)

    def test_blank_pdf_reports_no_text_after_ocr(self):
        result = io.BytesIO()
        pdf = canvas.Canvas(result)
        pdf.rect(50, 700, 100, 30)
        pdf.save()
        with patch('learner_api.assignment_answer_text._ocr_pdf_page', return_value=''):
            with self.assertRaisesRegex(AnswerTextError, 'even after scanning'):
                extract_answer_text(result.getvalue(), 'scan.pdf')

    def test_existing_pdf_page_limit_applies_before_ocr(self):
        result = io.BytesIO()
        pdf = canvas.Canvas(result)
        for _ in range(101):
            pdf.showPage()
        pdf.save()
        with patch('rapidocr.RapidOCR') as engine:
            with self.assertRaisesRegex(AnswerTextError, 'too many pages'):
                extract_answer_text(result.getvalue(), 'scan.pdf')
        engine.assert_not_called()

    @override_settings(AZURE_APPROVED_CONTAINER='approved')
    def test_loads_only_owned_approved_file_from_storage(self):
        cursor = MagicMock()
        cursor.fetchone.return_value = ('approved', 'blob-1', 'answer.docx')
        connection = MagicMock()
        connection.cursor.return_value.__enter__.return_value = cursor
        with patch('learner_api.assignment_answer_text.connections', {'enrolment': connection}), \
             patch('learner_api.assignment_answer_text.download_blob_bytes', return_value=word_file()) as download:
            answer = read_assignment_answer_file('apprenticeship', 'learner-1', 'activity-1', 'file-1')
        self.assertIn('Knowledge learned', answer)
        self.assertEqual(cursor.execute.call_args.args[1][:4], ['file-1', 'apprenticeship', 'learner-1', 'activity-1'])
        download.assert_called_once_with('approved', 'blob-1', max_bytes=50 * 1024 * 1024)

    @override_settings(AZURE_APPROVED_CONTAINER='approved')
    def test_unowned_or_unapproved_file_is_never_downloaded(self):
        cursor = MagicMock()
        cursor.fetchone.side_effect = [None, ('quarantine', 'blob-1', 'answer.docx')]
        connection = MagicMock()
        connection.cursor.return_value.__enter__.return_value = cursor
        with patch('learner_api.assignment_answer_text.connections', {'enrolment': connection}), \
             patch('learner_api.assignment_answer_text.download_blob_bytes') as download:
            for _ in range(2):
                with self.assertRaisesRegex(AnswerTextError, 'unavailable'):
                    read_assignment_answer_file('apprenticeship', 'learner-1', 'activity-1', 'file-1')
        download.assert_not_called()
