"""Stored-only previous Aptem review context. Never initializes or saves a form."""
from django.db.models.functions import Lower, Trim
from django.http import JsonResponse

from learner_api.models import LearnerProfile

from coach_api.reviews.domain.migrated_reviews import booking_event_type, review_family, source_is_completed
from coach_api.reviews.infrastructure.previous_review_sources import (
    _historical_summary, _normal, _previous_source_types, _programme, _source_identity, _sources, _text,
)
from coach_api.reviews.infrastructure.migrated_summary_binding import binding_state
from coach_api.reviews.application.migrated_review_planning import legacy_targets, stored_planning
from coach_api.models import ImportedReviewInstance
from coach_api.review_sources import ReviewIdentityConflict, booking_for_overlay

__all__ = [
    '_previous_source_types',
    '_sources',
    '_source_identity',
    '_programme',
    '_normal',
    'unavailable',
    'previous_review',
]


def unavailable(reason):
    return JsonResponse({
        "available": False, "reason": reason, "instance": None, "review": None,
        "summaryText": "", "transcriptText": "",
        "transcriptAvailable": False, "transcriptTruncated": False,
        "planningTargets": [],
    })


def previous_review(owner, event_key, *, profile_id=None):
    from coach_api.caseload.infrastructure import aptem_ids as aptem_identity
    from coach_api.caseload.infrastructure import profiles as caseload_profiles
    from coach_api.meetings.domain import summaries as meeting_summaries
    from coach_api.reviews.domain import migrated_reviews
    from coach_api.reviews.application import definitions as review_definitions
    from coach_api.meetings.infrastructure import stored_snapshots
    from coach_api.meetings.application import summary_payload

    owner = owner.strip().casefold()
    # This read only needs owned profile and Aptem identity. The dashboard
    # loader prefetches training plans and evidence for the whole caseload and
    # can outlast the request gateway before this single review is resolved.
    if profile_id is None:
        # An editable overlay already identifies the affected learner. Do not
        # load the coach's entire caseload to validate that review's targets.
        profile_id = ImportedReviewInstance.objects.filter(
            owner_email__iexact=owner, event_key=event_key,
        ).values_list('learner_profile_id', flat=True).first()
    if profile_id is not None:
        learners = list(LearnerProfile.objects.annotate(
            coach_email_key=Lower(Trim('coach_email')),
        ).filter(id=profile_id, coach_email_key=owner).only(
            'id', 'full_name', 'email', 'programme_id', 'cohort_id', 'group_id',
            'coach_email', 'learner_type', 'enrolment_id', 'aptem_id',
        ))
    else:
        # Historical imports without an overlay retain their existing lookup.
        learners = caseload_profiles.fetch_caseload_timetable_profiles(owner)
    definition = review_definitions._imported_review_definition(owner, event_key, pdf_only=True, learners=learners)
    if not definition:
        return JsonResponse({"detail": "Imported review not found for this coach."}, status=404)
    profile_id = definition["instance"]["learnerId"]
    aptem_ids, conflicts = aptem_identity.resolve_effective_aptem_ids(learners)
    if profile_id in conflicts or profile_id not in aptem_ids:
        return JsonResponse({"detail": "Imported review identity could not be verified."}, status=404)
    family = review_family(definition["historicalReview"].get("type"))
    if not family:
        return unavailable("Previous session context is not available for this review type.")

    sources = _sources(profile_id, family, **(
        {'include_progress_family': True} if family in {'PR', 'PR_SKILLS_RADAR'} else {}
    ))
    current_id = str(definition["historicalReview"]["id"])
    current = [(row, review) for row, review in sources if str(row["id"]) == current_id]
    if len(current) != 1 or not _source_identity(current[0][0], profile_id, aptem_ids[profile_id]):
        return JsonResponse({"detail": "Imported review identity could not be verified."}, status=404)
    current_row, current_review = current[0]
    target = current_review["plannedDate"]
    if not target:
        return unavailable("This imported review has no planned date, so its previous session cannot be identified.")

    programme = _programme(current_row, current_review) or _normal(definition.get("programme"))
    candidates = []
    for row, review in sources:
        if str(row["id"]) == current_id:
            continue
        # The learner profile is the enrolment boundary. Explicit captured
        # programme metadata additionally excludes reviews from an older programme.
        prior_programme = _programme(row, review)
        if programme and prior_programme and programme != prior_programme:
            continue
        planned = review["plannedDate"]
        if not planned:
            return unavailable("An imported review has no planned date, so the previous session order cannot be verified.")
        if planned == target:
            return unavailable("Multiple imported reviews share this planned date. The previous session is ambiguous.")
        if planned < target:
            candidates.append((row, review))
    if not candidates:
        return unavailable("There is no previous imported session for this review type and programme.")
    latest = max(review["plannedDate"] for _, review in candidates)
    previous = [(row, review) for row, review in candidates if review["plannedDate"] == latest]
    if len(previous) != 1:
        return unavailable("Multiple imported reviews share the previous planned date. The previous session is ambiguous.")
    row, review = previous[0]
    previous_family = review_family(review.get('type'))
    if not _source_identity(row, profile_id, aptem_ids[profile_id]):
        return unavailable("The previous imported review's learner identity could not be verified.")

    overlays = list(ImportedReviewInstance.objects.filter(source_review_id=row["id"])[:2])
    if len(overlays) > 1:
        return unavailable("The previous imported review has conflicting working copies.")
    overlay = overlays[0] if overlays else None
    if overlay and (overlay.learner_id != profile_id or overlay.owner_email.casefold() != owner):
        return unavailable("The previous session is not assigned to this coach.")
    # Recheck the selected source through the same caseload gate as a form read.
    key = overlay.event_key if overlay else f"imported-review:{review['aptemReviewId']}"
    prior_definition = review_definitions._imported_review_definition(owner, key, pdf_only=True, learners=learners)
    if (not prior_definition or prior_definition["instance"]["learnerId"] != profile_id
            or str(prior_definition["historicalReview"]["id"]) != str(row["id"])):
        return unavailable("The previous session is no longer available to this coach.")

    historical = source_is_completed(review)
    status = "completed" if historical else overlay.status if overlay else review["status"]
    if status not in {"in-progress", "awaiting-signature", "completed"}:
        return unavailable("The previous session has not started yet.")
    summary = _historical_summary(review) if historical else ""
    planning_targets = legacy_targets(review.get("sections"), {}, previous_family, historical=True) if historical else []
    transcript = ""
    if overlay and not historical:
        source = (overlay.template_snapshot or {}).get("templateSource") or {}
        if source.get("family") and source["family"] != previous_family:
            return unavailable("The previous review's template does not match its imported type.")
        # Global templates carry no programme key. Never compare Aptem programme
        # IDs with LMS IDs; only a frozen LMS programme key uses this namespace.
        expected_key = migrated_reviews.programme_key(definition.get("programmeId"), definition.get("programme"))
        if source.get("programmeKey") and source["programmeKey"] != expected_key:
            return unavailable("The previous review belongs to a different programme.")
        planning_targets = stored_planning(overlay).get('targets') or legacy_targets(
            (overlay.template_snapshot or {}).get('sections'), overlay.answers or {}, previous_family)
        binding = binding_state(overlay)
        if binding.get("status") == "invalid-binding":
            return unavailable("The previous review's saved summary mapping needs attention.")
        if binding.get("answerPresent"):
            value = binding.get("answer")
            summary = value.strip() if isinstance(value, str) else ""
        try:
            record = booking_for_overlay(overlay)
        except ReviewIdentityConflict:
            return unavailable("The previous session's calendar association could not be verified.")
        if record:
            if record.owner_email.casefold() != owner or record.event_type != booking_event_type(previous_family):
                return unavailable("The previous session's calendar association could not be verified.")
            # Previous imported Reviews are bound to a verified Teams meeting,
            # not to the appointment's planned time window. Keep source/event
            # identity checks, then read only transcript IDs selected for this
            # exact saved meeting. Native callers keep the legacy selector.
            from coach_api.migrated_session_scope import stored_transcript_selection

            snapshot = stored_snapshots.stored_coach_meeting_snapshot(record)
            selection = stored_transcript_selection(record, snapshot, meeting_scoped=True)
            stored = (stored_snapshots.stored_coach_meeting_transcript_for_summary(
                record, artifact_ids=selection['artifactIds'])
                if selection['code'] is None and selection['artifactIds'] else None)
            transcript = _text(stored.get("text")) if stored else ""
            if binding.get('status') == 'no-binding':
                from coach_api.migrated_session_scope import summary_matches_session
                state = overlay.meeting_intelligence or {}
                if (state.get('summaryStatus') in {'ready', 'edited'}
                        and (state.get('source') == 'upload' or summary_matches_session(state, record, stored))):
                    summary = meeting_summaries.meeting_summary_plain_text(state.get('summary') or {})

    limit = summary_payload.COACH_MEETING_SUMMARY_TRANSCRIPT_CHARS
    completed_at = review["completedDate"] if historical else overlay.completed_at if overlay else None
    return JsonResponse({
        "available": True, "reason": "",
        "instance": {
            "id": key, "occurrenceNumber": None, "targetDate": review["plannedDate"],
            "completedAt": completed_at.isoformat() if hasattr(completed_at, "isoformat") else completed_at,
            "status": status,
        },
        "review": {"name": review["name"], "reviewTemplateId": None,
                   "reviewTypeCode": "aptem_mcm" if previous_family == "MCM" else "aptem_progress_review"},
        "summaryText": summary, "transcriptText": transcript[:limit],
        "transcriptAvailable": bool(transcript), "transcriptTruncated": len(transcript) > limit,
        "planningTargets": planning_targets,
    })
