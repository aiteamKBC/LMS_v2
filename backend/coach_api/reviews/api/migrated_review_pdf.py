"""Adapt persisted Aptem continuation data to the shared PDF presentation.

No Native lifecycle dependency and no template, progress or intelligence lookup.
The caller supplies the existing persisted learner/calendar display context.
"""
from curriculum_api.review_management.domain.pdf_policy import EXPORTABLE_REVIEW_TYPES
from curriculum_api.review_management.domain.pdf_policy import REVIEW_TYPE_MCM
from curriculum_api.review_management.domain.pdf_policy import REVIEW_TYPE_PROGRESS_REVIEW

from coach_api.reviews.infrastructure.migrated_review_render import (
    FAMILIES,
    SIGNATURE_ORDER,
    PROVENANCE,
    pdf_family,
    review_pdf_data,
    render_migrated_pdf,
)

__all__ = [
    "FAMILIES",
    "SIGNATURE_ORDER",
    "PROVENANCE",
    "pdf_family",
    "review_pdf_data",
    "render_migrated_pdf",
    "stored_pdf_response",
]


def stored_pdf_response(overlay, document):
    """One stored document and filename convention for every authorized viewer."""
    import re
    from django.http import HttpResponse

    code = REVIEW_TYPE_MCM if pdf_family(overlay) == "MCM" else REVIEW_TYPE_PROGRESS_REVIEW
    identifier = re.sub(r"[^A-Za-z0-9_-]", "", str(overlay.pk))
    prefix = "personal-support-plan" if pdf_family(overlay) == "PSP" else EXPORTABLE_REVIEW_TYPES[code]
    response = HttpResponse(bytes(document.pdf_bytes), content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{prefix}-{identifier}.pdf"'
    response["Cache-Control"] = "private, no-store"
    return response
