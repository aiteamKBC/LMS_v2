"""The generation pipeline shared by generate, bulk-generate, edit and re-upload: render, store and record each deck version."""
import io
import json
import logging
from datetime import date, datetime

from django.conf import settings
from progress_reviews_api import mcm, runs, storage
from progress_reviews_api.identity import (
    LearnerIdentityError,
    identity_for_run,
    identity_from_enrolment_id,
)
from progress_reviews_api.period import resolve_review_period
from progress_reviews_api.pptx_generator import generate_progress_review_pptx
from progress_reviews_api.review_decks.domain.deck_rules import (
    GenerationError,
    _deck_label,
    _period_of,
    _programme_window,
    _slugify,
)
from progress_reviews_api.review_decks.infrastructure.learner_sources import (
    _curriculum_programme_id,
)
from progress_reviews_api.review_pack import build_review_pack

logger = logging.getLogger('progress_reviews_api.views')


def _render_deck(pack, review_kind, run_id):
    try:
        if review_kind == mcm.REVIEW_KIND:
            return mcm.generate_mcm_pptx(pack)
        return generate_progress_review_pptx(pack)
    except Exception as exc:
        logger.exception("Progress review PPTX generation failed for run %s", run_id)
        runs.mark_run_failed(run_id, [str(exc)])
        raise GenerationError("PPTX generation failed.", 500) from exc


def _store_deck(
    *, run_id, learner_identity, period, pack, review_kind, generated_by,
    pptx_bytes=None, parent_run_id=None, revision_source="generated", save_as_draft=False,
) -> dict:
    """Record one deck version: the run, the pack it came from, the rendered
    (or uploaded) PPTX in blob storage, and its file row. Shared by generate,
    edit and re-upload so every version is stored and audited the same way."""
    runs.create_run(
        run_id=run_id,
        learner_kind=learner_identity.learner_kind,
        learner_id=learner_identity.profile_id,
        period=period,
        generated_by=generated_by, review_kind=review_kind,
        parent_run_id=parent_run_id, revision_source=revision_source,
    )
    runs.insert_snapshot(run_id, pack)
    runs.save_warnings(run_id, pack["source_warnings"])

    if not storage.storage_configured():
        runs.mark_run_failed(run_id, ["PPTX storage is not configured (AZURE_STORAGE_ACCOUNT/AZURE_STORAGE_KEY missing)."])
        raise GenerationError("PPTX storage is not configured.", 503)

    if pptx_bytes is None:
        pptx_bytes = _render_deck(pack, review_kind, run_id)

    learner_slug = _slugify(pack["learner"]["full_name"])
    prefix = "monthly-coaching-meeting" if review_kind == mcm.REVIEW_KIND else "progress-review"
    suffix = "" if revision_source == "generated" else f"-{revision_source}"
    filename = f"{prefix}-{learner_slug}-{period.review_date.isoformat()}{suffix}.pptx"
    # Keep the historical storage path stable. The value comes only from the
    # validated canonical profile relationship, never from numeric coincidence.
    blob_name = (
        f"{learner_identity.learner_kind}/{learner_identity.enrolment_id}/"
        f"{run_id}/{filename}"
    )

    try:
        storage.upload_pptx(io.BytesIO(pptx_bytes), blob_name)
    except Exception as exc:
        logger.exception("Progress review PPTX upload failed for run %s", run_id)
        runs.mark_run_failed(run_id, [f"Upload failed: {exc}"])
        raise GenerationError("PPTX was generated but could not be stored.", 502) from exc

    generation_status = "draft" if save_as_draft else "completed"
    try:
        runs.finalize_run_with_pptx(
            run_id,
            container=settings.AZURE_PROGRESS_REVIEW_CONTAINER,
            blob_name=blob_name,
            original_filename=filename,
            size_bytes=len(pptx_bytes),
            generated_by=generated_by,
            generation_status=generation_status,
        )
    except Exception as exc:
        logger.exception("Progress review PPTX metadata finalization failed for run %s", run_id)
        runs.mark_run_failed(run_id, ["PPTX metadata finalization failed."])
        raise GenerationError("PPTX metadata could not be saved.", 500) from exc

    return {
        "reviewId": run_id,
        "learnerId": learner_identity.enrolment_id,
        "reviewNumber": period.review_number,
        "reviewDate": period.review_date.isoformat(),
        "reviewPeriodStart": period.review_period_start.isoformat(),
        "reviewPeriodEnd": period.review_period_end.isoformat(),
        "generationStatus": generation_status,
        "revisionSource": revision_source,
        "sourceWarnings": pack["source_warnings"],
        "downloadUrl": f"/progress_reviews_api/{run_id}/download/",
    }


def _generate_for_learner(
    learner_id: int, *, review_date=None, generated_by="system", review_kind="progress_review", uploaded_pptx=None,
    save_as_draft=False,
) -> dict:
    """Build the learner's pack and store a deck for it: rendered from the
    template, or — with `uploaded_pptx` — the owner's own presentation, kept
    alongside the same real-data pack so it can still be edited later."""
    is_mcm = review_kind == mcm.REVIEW_KIND
    try:
        learner_identity = identity_from_enrolment_id(learner_id)
    except LearnerIdentityError:
        raise GenerationError(f"No learner found with id {learner_id}.", 404)
    start, end, _kind, source = _programme_window(learner_identity)
    if start is None:
        raise GenerationError("This learner has no programme start date recorded.", 422)

    if is_mcm:
        period = mcm.build_mcm_period(review_date or date.today(), programme_id=_curriculum_programme_id(source))
    else:
        period = resolve_review_period(
            programme_start=start, programme_end=end, today=date.today(), review_date=review_date,
            programme_id=_curriculum_programme_id(source),
        )
    run_id = runs.new_run_id()

    try:
        pack = build_review_pack(learner_identity, period, review_id=run_id, generated_by=generated_by)
    except LearnerIdentityError as exc:
        raise GenerationError(str(exc), 404) from exc

    if is_mcm:
        mcm.label_pack(pack)
        if uploaded_pptx is None:
            from learner_api.standard_mcm_presentation import FORMAT
            pack.setdefault('review', {})['presentation_format'] = FORMAT
            pack['manual_slides'] = []

    if not pack["learner"]["active_status"]:
        raise GenerationError(
            f"{_deck_label(review_kind)} PPTX generation is only available for active learners.", 409,
        )

    return _store_deck(
        run_id=run_id, learner_identity=learner_identity, period=period, pack=pack,
        review_kind=review_kind, generated_by=generated_by, pptx_bytes=uploaded_pptx,
        revision_source="uploaded" if uploaded_pptx is not None else "generated",
        save_as_draft=save_as_draft,
    )


def _new_revision(run, learner_identity, pack, *, edited_by, revision_source, pptx_bytes=None):
    run_id = runs.new_run_id()
    pack["review"]["review_id"] = run_id
    pack["review"]["revision"] = {
        "source": revision_source, "parent_run_id": run["id"],
        "by": edited_by, "at": datetime.now().isoformat(timespec="seconds"),
    }
    return _store_deck(
        run_id=run_id, learner_identity=learner_identity,
        period=_period_of(run), pack=pack, review_kind=run.get("review_kind") or "progress_review",
        generated_by=edited_by, pptx_bytes=pptx_bytes,
        parent_run_id=run["id"], revision_source=revision_source,
    )


def _result_for_run(run, learner_identity=None):
    """Return the same response shape as generation for a newly published run."""
    learner_identity = learner_identity or identity_for_run(run)
    snapshot = runs.get_snapshot(run["id"]) or {}
    snapshot_warnings = snapshot.get("source_warnings", []) if isinstance(snapshot, dict) else []
    warnings = run.get("source_warnings") or snapshot_warnings
    if isinstance(warnings, str):
        try:
            warnings = json.loads(warnings)
        except (TypeError, ValueError):
            warnings = []
    return {
        "reviewId": run["id"],
        "learnerId": learner_identity.enrolment_id,
        "reviewNumber": run.get("review_number"),
        "reviewDate": run["review_date"].isoformat(),
        "reviewPeriodStart": run["review_period_start"].isoformat(),
        "reviewPeriodEnd": run["review_period_end"].isoformat(),
        "generationStatus": run["generation_status"],
        "revisionSource": run.get("revision_source") or "generated",
        "sourceWarnings": warnings,
        "downloadUrl": f"/progress_reviews_api/{run['id']}/download/",
    }
