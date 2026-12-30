"""Approved evidence files and the readable text inside them."""
import logging

from coach_api.ai_feedback.domain.draft_values import MAX_FILE_CHARS, _evidence_file_format, _s
from django.conf import settings
from django.db import DatabaseError, connections

logger = logging.getLogger('coach_api.ai_marking')


def extract_file_text(content_type, filename, data):
    """Readable text from an uploaded evidence file, or '' when there is none.

    Never raises. A file that cannot be parsed is reported to the coach as
    unreadable rather than failing the whole request -- the rest of the
    submission is still worth marking.
    """
    suffix = _evidence_file_format(content_type, filename)
    try:
        if suffix == ".pdf":
            import pypdf
            import io

            reader = pypdf.PdfReader(io.BytesIO(data))
            pages = [page.extract_text() or "" for page in reader.pages]
            return "\n\n".join(page for page in pages if page.strip())
        if suffix == ".docx":
            import docx
            import io

            document = docx.Document(io.BytesIO(data))
            parts = [p.text for p in document.paragraphs if p.text.strip()]
            # Tables carry a lot of portfolio evidence -- KPI figures, action
            # plans -- and are invisible if only paragraphs are read.
            for table in document.tables:
                for row in table.rows:
                    cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
                    if cells:
                        parts.append(" | ".join(cells))
            return "\n".join(parts)
        if suffix == ".pptx":
            import io
            from pptx import Presentation

            presentation = Presentation(io.BytesIO(data))

            def shape_text(shapes):
                for shape in shapes:
                    if shape.has_text_frame and shape.text.strip():
                        yield shape.text
                    if shape.has_table:
                        for row in shape.table.rows:
                            yield " | ".join(cell.text for cell in row.cells)
                    if hasattr(shape, "shapes"):
                        yield from shape_text(shape.shapes)

            parts = []
            for number, slide in enumerate(presentation.slides, 1):
                text = "\n".join(shape_text(slide.shapes)).strip()
                if slide.has_notes_slide:
                    notes = slide.notes_slide.notes_text_frame
                    if notes is not None and notes.text.strip():
                        text += f"\nSpeaker notes: {notes.text}"
                if text.strip():
                    parts.append(f"Slide {number}\n{text}")
            return "\n\n".join(parts)
        if suffix in {".txt", ".md"}:
            return data.decode("utf-8", errors="replace")
    except Exception:  # noqa: BLE001 - an unreadable file is a reportable state
        logger.warning("Could not extract text from an evidence file.")
        return ""
    return ""


def collect_evidence_files(learner_kind, learner_id, activity_id, selected_file_ids=None):
    """Approved evidence for this submission, with text where we can read it.

    Use the same database and section_ref as the upload and evidence-list APIs.
    component_ref is optional lineage, so relying on it loses valid uploads.
    Only approved files are read:
    a pending file has not cleared scanning, and sending it to a third party
    before it has would defeat the point of the quarantine.
    """
    files = []
    selection_params = []
    if selected_file_ids is None:
        selection = 'AND section_ref = %s'
        selection_params.append(_s(activity_id))
    else:
        ids = sorted(set(str(value) for value in selected_file_ids if value))
        if not ids:
            return []
        selection = 'AND cast(id as text) IN (' + ', '.join(['%s'] * len(ids)) + ')'
        selection_params.extend(ids)
    try:
        with connections["enrolment"].cursor() as cur:
            from learner_api.evidence_ownership import profile_id_for_source
            learner_profile_id = profile_id_for_source(cur, learner_kind, learner_id)
            if learner_profile_id is None:
                return []
            cur.execute(
                f"""
                SELECT blob_name, original_filename, content_type, size_bytes
                  FROM "Learner"."evidence_files"
                 WHERE learner_kind = %s
                   AND learner_profile_id = %s
                   {selection}
                   AND status = 'approved'
                 ORDER BY uploaded_at
                """,
                [_s(learner_kind), learner_profile_id, *selection_params],
            )
            rows = cur.fetchall()
    except DatabaseError as exc:
        logger.warning("Could not list evidence files for AI feedback.")
        raise RuntimeError("The uploaded evidence could not be loaded. Please try again.") from exc

    from learner_api.evidence_storage import download_blob_bytes

    for blob_name, filename, content_type, size_bytes in rows:
        entry = {"filename": filename, "contentType": content_type, "size": size_bytes, "text": ""}
        if _evidence_file_format(content_type, filename):
            try:
                data = download_blob_bytes(settings.AZURE_APPROVED_CONTAINER, blob_name)
                entry["text"] = extract_file_text(content_type, filename, data)[:MAX_FILE_CHARS]
            except Exception:  # noqa: BLE001 - storage is best-effort here
                logger.warning("Could not download an evidence file for AI feedback.")
        files.append(entry)
    return files
