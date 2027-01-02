"""Resolve the review events of a coach's learners from the curriculum review
occurrences, booked events and imported reviews.
"""
from coach_api.caseload.infrastructure.aptem_ids import (
    ReviewEnrolmentIdentityUnavailable,
    resolve_effective_aptem_ids,
)
from coach_api.caseload.infrastructure.profiles import (
    fetch_source_schedule_rows,
    resolve_caseload_source_row,
)
from coach_api.review_categories import review_event_category
from coach_api.reviews.domain.types import (
    REVIEW_ANCHOR_INVALID_START,
    REVIEW_ANCHOR_MISSING_ROW,
    REVIEW_ANCHOR_MISSING_START,
    review_event_type_for_type_code,
)
from coach_api.reviews.infrastructure.templates import (
    resolve_curriculum_programme_id,
    resolve_curriculum_review_occurrences,
)
from coach_api.shared.domain.values import clean_text, row_value
from coach_api.shared.infrastructure.log import logger
from datetime import date

import curriculum_api.review_management.application.learner_occurrences as review_application_learner_occurrences
import curriculum_api.review_management.domain.instance_rules as review_domain_instance_rules
from coach_api.timetable.application.aptem_review_events import fetch_aptem_review_events
from coach_api.timetable.application.events import (
    build_generated_calendar_event,
    learner_employer_attendee,
)
from coach_api.timetable.application.review_anchors import (
    log_review_anchor_skip,
    resolve_review_anchor_date,
    resolve_schedule_window,
    resolve_learner_review_end_date,
)
from curriculum_api.catalogue.domain.values import parse_int
from django.db import DatabaseError
from learner_api.models import Employer, LearnerProfile


def resolve_coach_review_events(
    owner_email: str,
    owner_name: str,
    learners: list[LearnerProfile],
    *,
    start_date: date | None = None,
    end_date: date | None = None,
    source_schedule_rows: tuple[dict, dict] | None = None,
    imported_window: tuple[date, date] | None = None,
) -> dict:
    """An Aptem identity always owns its imported Review source, even if empty."""
    unavailable_profiles: frozenset[int] = frozenset()
    try:
        aptem_by_profile, identity_conflicts = resolve_effective_aptem_ids(learners, strict=True)
    except ReviewEnrolmentIdentityUnavailable as exc:
        # A missing linked row affects only its learners. Keep them out of both
        # source branches; an unknown identity must never become Native fallback.
        # Real query/connection failures still propagate to the caller.
        unavailable_profiles = exc.profile_ids
        learners = [row for row in learners if int(row.id) not in unavailable_profiles]
        aptem_by_profile, identity_conflicts = resolve_effective_aptem_ids(learners, strict=True)
    aptem_reviews_available = True
    try:
        aptem_events, aptem_contributors = fetch_aptem_review_events(
            learners,
            aptem_by_profile,
            owner_email=owner_email,
            owner_name=owner_name,
            # Window filtering follows local booking enrichment in the timetable.
            start_date=None,
            end_date=None,
            **({'calendar_window': imported_window} if imported_window is not None else {}),
        )
    except DatabaseError as exc:
        # Imported reviews are one source in a mixed timetable. A slow or
        # temporarily unavailable Aptem mirror must not turn Curriculum reviews,
        # catch-ups and the rest of the coach calendar into a 503.
        logger.warning("Could not load Aptem reviews for coach timetable: %s", exc)
        aptem_reviews_available = False
        aptem_events, aptem_contributors = [], set()
    commercial_rows, enrolment_rows = (
        source_schedule_rows if source_schedule_rows is not None else fetch_source_schedule_rows(learners)
    )
    sources_by_learner = {
        str(learner.id): resolve_caseload_source_row(
            learner, commercial_rows=commercial_rows, enrolment_rows=enrolment_rows,
        ) for learner in learners
    }
    native_learners = [
        learner for learner in learners
        if int(learner.id) not in aptem_by_profile and int(learner.id) not in identity_conflicts
    ]
    contact_profiles = {str(row.id) for row in native_learners} | {
        str(event.get('learnerId')) for event in aptem_events if review_event_category(event) == 'progress-review'}
    employer_sources = [
        sources_by_learner[str(learner.id)] or getattr(learner, "_caseload_source", None)
        for learner in learners if str(learner.id) in contact_profiles
    ]
    employer_ids = {parse_int(row_value(source, "employer_id", "Employer_id", "employerId", "EmployerId"), 0)
                    for source in employer_sources}
    employer_ids.discard(0)
    try:
        employers_by_id = {employer.pk: employer for employer in Employer.objects.filter(pk__in=employer_ids).only(
            "id", "first_name", "surname", "email",
        )} if employer_ids else {}
    except DatabaseError:
        # Preserve the contact adapter's best-effort fallback without retrying
        # an unavailable employer table separately for every learner.
        logger.warning('Review employer contacts could not be loaded; using linked source contacts.')
        employers_by_id = {}
    events: list[dict] = list(aptem_events)
    # Imported PRs use the same linked employer as native PR invitations.
    # Resolve once per learner, using the already loaded source identities.
    learners_by_id = {str(learner.id): learner for learner in learners}
    employer_attendees: dict[str, dict[str, str]] = {}
    for index, event in enumerate(events):
        learner_id = str(event.get("learnerId") or "")
        learner = learners_by_id.get(learner_id)
        if learner is None or review_event_category(event) != "progress-review":
            continue
        if learner_id not in employer_attendees:
            source_row = sources_by_learner[learner_id]
            employer_attendees[learner_id] = learner_employer_attendee(
                learner, source_row, employers_by_id=employers_by_id,
            )
        attendee = employer_attendees[learner_id]
        if attendee:
            events[index] = {**event, "employerName": attendee["name"], "employerEmail": attendee["email"]}
    issues: list[dict[str, str]] = [
        {"learnerId": str(profile_id), "code": "aptem_identity_conflict"}
        for profile_id in sorted(identity_conflicts)
    ]
    issues.extend(
        {"learnerId": str(profile_id), "code": "review_identity_unavailable"}
        for profile_id in sorted(unavailable_profiles)
    )
    if not aptem_reviews_available:
        issues.extend(
            {"learnerId": str(profile_id), "code": "aptem_reviews_unavailable"}
            for profile_id in sorted(aptem_by_profile)
        )
    if aptem_reviews_available:
        issues.extend({"learnerId": str(profile_id), "code": "aptem_source_missing"}
                      for profile_id in sorted(set(aptem_by_profile) - aptem_contributors))
    counts = {
        "progressReviewRows": sum(1 for event in aptem_events if review_event_category(event) == "progress-review"),
        "mcrRows": sum(1 for event in aptem_events if event["source"] == "mcr"),
        "reviewRows": sum(1 for event in aptem_events if review_event_category(event) == "review"),
        "learnersWithDates": len(aptem_contributors),
        "reviewAnchorSkipped": 0,
        "reviewAnchorSkipReasons": {},
        "aptemReviewRows": len(aptem_events),
        "curriculumReviewRows": 0,
        "aptemLearners": len(aptem_by_profile),
        "curriculumLearners": len(native_learners),
        "curriculumMcmFallbackLearners": 0,
    }
    review_template_cache = review_application_learner_occurrences.ReviewTemplateCache()
    programme_cache = {}

    for learner in native_learners:
        programme_key = getattr(learner, "programme_id", None) or getattr(learner, "programme", None)
        if programme_key not in programme_cache:
            programme_cache[programme_key] = resolve_curriculum_programme_id(programme_key)
        programme_id = programme_cache[programme_key]
        template_identifiers = review_application_learner_occurrences.programme_review_template_identifiers(
            programme_id, template_cache=review_template_cache,
        )
        if not programme_id:
            issues.append({"learnerId": str(learner.id), "code": "missing_curriculum_programme"})
        elif not template_identifiers:
            issues.append({"learnerId": str(learner.id), "code": "no_enabled_review_templates"})

        review_anchor, anchor_reason = resolve_review_anchor_date(learner.id, commercial_rows, enrolment_rows)
        if review_anchor is None:
            log_review_anchor_skip(learner, anchor_reason, programme_id=programme_id, template_cache=review_template_cache)
            counts["reviewAnchorSkipped"] += 1
            counts["reviewAnchorSkipReasons"][anchor_reason] = counts["reviewAnchorSkipReasons"].get(anchor_reason, 0) + 1
            if template_identifiers:
                issue_code = {
                    REVIEW_ANCHOR_MISSING_ROW: "missing_learner_enrolment",
                    REVIEW_ANCHOR_MISSING_START: "missing_learner_start_date",
                    REVIEW_ANCHOR_INVALID_START: "invalid_learner_start_date",
                }.get(anchor_reason, "review_schedule_unavailable")
                issues.append({"learnerId": str(learner.id), "code": issue_code})
            continue

        learner_start_date, learner_end_date = resolve_schedule_window(
            learner.id, commercial_rows, enrolment_rows, learner, prefer_learner_dates=True,
        )
        schedule_source = commercial_rows.get(learner.id) or enrolment_rows.get(learner.id)
        review_end_date = resolve_learner_review_end_date(schedule_source)
        gateway_date = getattr(learner, "gateway_review_date", None)
        if learner_start_date and learner_end_date and learner_end_date <= learner_start_date:
            learner_end_date = None
        if not learner_start_date or not (learner_end_date or review_end_date or gateway_date):
            issues.append({"learnerId": str(learner.id), "code": "review_schedule_unavailable"})
            continue

        source_row = sources_by_learner[str(learner.id)]
        employer_attendee = learner_employer_attendee(learner, source_row, employers_by_id=employers_by_id)
        counts["learnersWithDates"] += 1
        learner_status = clean_text(getattr(learner, "programme_status", None) or getattr(learner, "status", None))
        window_start = max(start_date or learner_start_date, learner_start_date)
        window_end = min(end_date or learner_end_date, learner_end_date) if learner_end_date else None
        gateway_window = review_application_learner_occurrences.GatewayReviewWindow(
            cycle_end=review_end_date or learner_end_date,
            milestone_date=gateway_date,
            learner_end_date=review_end_date,
            requested_end=end_date,
        )
        if review_end_date and end_date:
            review_end_date = min(review_end_date, end_date)
        for occurrence in resolve_curriculum_review_occurrences(
            programme_id=programme_id,
            learner_id=learner.id,
            learner_status=learner_status,
            learner_start_date=review_anchor,
            window_start=window_start,
            window_end=window_end,
            learner_review_window_end=review_end_date,
            gateway_window=gateway_window,
            template_cache=review_template_cache,
            learner_scope={
                "cohort_id": getattr(learner, "cohort_id", None),
                "cohort": getattr(learner, "cohort", None),
                "group_id": getattr(learner, "group_id", None),
                "group": getattr(learner, "group_name", None),
            },
        ):
            event_type = review_event_type_for_type_code(occurrence.get("reviewTypeCode"))
            event = build_generated_calendar_event(
                learner=learner,
                owner_email=owner_email,
                owner_name=owner_name,
                event_type=event_type,
                sequence=occurrence["occurrenceNumber"] or 1,
                target_date=occurrence["targetDate"],
                source_row=source_row,
                employer_attendee=employer_attendee if event_type == "progress-review" else None,
                review_template_id=occurrence["reviewTemplateId"],
                review_title=occurrence["reviewName"],
                review_type=occurrence,
                occurrence_source=occurrence.get("occurrenceSource", review_domain_instance_rules.OCCURRENCE_SOURCE_GENERATED),
                manual_addition_id=occurrence.get("additionId"),
            )
            event["reviewSource"] = "curriculum"
            events.append(event)
            counts["curriculumReviewRows"] += 1
            if event_type == "mcr":
                counts["mcrRows"] += 1
            elif event_type == "progress-review":
                counts["progressReviewRows"] += 1
            else:
                counts["reviewRows"] += 1

    return {
        "events": events,
        "reviewGenerationIssues": issues,
        "sourceCounts": counts,
        "aptemProfileIds": set(aptem_by_profile),
    }
