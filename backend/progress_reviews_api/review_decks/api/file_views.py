"""Deck download link and in-page PDF preview."""
import io
import logging

from django.http import HttpResponse, JsonResponse
from progress_reviews_api import pdf_preview, storage
from progress_reviews_api.review_decks.api.deck_access import _authorised_pptx_file
from progress_reviews_api.review_decks.api.request_values import _error

logger = logging.getLogger('progress_reviews_api.views')


def download(request, review_id):
    if request.method != "GET":
        return _error("Method not allowed.", 405)
    pptx_file, error = _authorised_pptx_file(request, review_id)
    if error:
        return error
    url = storage.download_sas_for(pptx_file["container"], pptx_file["blob_name"], pptx_file["original_filename"])
    return JsonResponse({"url": url, "filename": pptx_file["original_filename"]})


def preview(request, review_id):
    """The deck as a PDF for the in-page viewer (see pdf_preview.py), served by
    the app itself so no storage link is ever handed to an outside viewer."""
    if request.method != "GET":
        return _error("Method not allowed.", 405)
    pptx_file, error = _authorised_pptx_file(request, review_id)
    if error:
        return error
    pdf_blob = f"{pptx_file['blob_name']}.pdf"
    container = pptx_file["container"]
    if storage.blob_exists(container, pdf_blob):
        data = storage.download_bytes(container, pdf_blob)
    else:
        try:
            data = pdf_preview.convert_pptx_to_pdf(storage.download_bytes(container, pptx_file["blob_name"]))
        except pdf_preview.PreviewUnavailable as exc:
            logger.warning("Progress review PDF preview failed for run %s: %s", review_id, exc)
            return _error(str(exc), 503)
        try:
            storage.upload_pdf(io.BytesIO(data), pdf_blob)
        except Exception:
            logger.warning("Could not cache the PDF preview for run %s.", review_id, exc_info=True)
    filename = pptx_file["original_filename"].rsplit(".", 1)[0] + ".pdf"
    response = HttpResponse(data, content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="{filename}"'
    response["Cache-Control"] = "private, no-store"
    return response
