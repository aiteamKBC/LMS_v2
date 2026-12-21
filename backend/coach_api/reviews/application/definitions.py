"""The review definition (native or imported) behind a review instance."""

from learner_api.aptem_review_visibility import ABSENT
from coach_api.caseload.infrastructure.aptem_ids import resolve_effective_aptem_ids
from coach_api.caseload.infrastructure.profiles import fetch_caseload_timetable_profiles
from coach_api.migrated_reviews import EDITABLE_STATUSES as MIGRATED_EDITABLE_STATUSES
from coach_api.migrated_reviews import booking_event_type as migrated_booking_event_type
from coach_api.migrated_reviews import has_lms_completion_history
from coach_api.migrated_reviews import bookable_source_status
from coach_api.migrated_reviews import programme_key as migrated_programme_key
from coach_api.migrated_reviews import render_sections as render_migrated_sections
from coach_api.migrated_reviews import review_family as migrated_review_family
from coach_api.migrated_reviews import source_is_completed as migrated_source_is_completed
from coach_api.migrated_templates import resolution_metadata
from coach_api.migrated_templates import resolve_template as resolve_migrated_template
from coach_api.migrated_templates import snapshot_assignment_valid
from coach_api.models import CoachCalendarEvent
from coach_api.models import ImportedReviewInstance
from coach_api.reviews.application.imported import _imported_review_has_usable_form
from coach_api.reviews.application.imported import _imported_review_progress_snapshot
from coach_api.reviews.application.instances import _review_instance_calendar_record
from coach_api.reviews.application.instances import _review_learner_identity
from coach_api.reviews.application.meeting_summary import _review_instance_meeting_summary_source
from coach_api.reviews.domain.imported_forms import _IMPORTED_MCM_SECTION_ORDER
from coach_api.reviews.domain.imported_forms import _imported_mcm_section_rank
from coach_api.reviews.domain.imported_forms import _imported_review_field
from coach_api.reviews.domain.imported_forms import _migrated_booking_adoption_version
from coach_api.reviews.domain.types import REVIEW_TYPE_CODE_MCM
from coach_api.shared.domain.dates import format_time_value
from coach_api.shared.domain.values import clean_email
from coach_api.shared.domain.values import clean_text
from coach_api.shared.infrastructure.databases import get_learner_db_alias
from coach_api.timetable.infrastructure.calendar_records import calendar_record_has_launch_url
from django.db import connections
from learner_api.models import LearnerProfile
from learner_api.review_history import REVIEW_TYPES
from learner_api.review_history import _sections_by_review
from learner_api.review_history import _serialize_review
import curriculum_api.review_management.application.instance_definitions as review_application_instance_definitions
import curriculum_api.review_management.application.instance_progress as review_application_instance_progress
import curriculum_api.review_management.domain.instance_rules as review_domain_instance_rules
import json


def _coach_review_instance_definition(instance_row):
    definition = review_application_instance_definitions.review_instance_form_definition(instance_row)
    if (definition.get('template', {}).get('reviewTypeCode') == REVIEW_TYPE_CODE_MCM
            and definition.get('signatures', {}).get('advisor', {}).get('signed')):
        from coach_api import mcm_monthly_log
        definition['coachMonthlyLog'] = mcm_monthly_log.status(
            instance_row.get('learner_id'), instance_row.get('target_date'))
    learner = LearnerProfile.objects.filter(pk=instance_row.get("learner_id")).only(
        "full_name", "email", "programme_id", "enrolment_id",
    ).first()
    definition.update(_review_learner_identity(learner))
    if definition.get('template', {}).get('reviewTypeCode') == REVIEW_TYPE_CODE_MCM and learner and learner.enrolment_id:
        from coach_api.mcm_monthly_log import reporting_month
        month = reporting_month(instance_row.get('target_date'))
        if month:
            definition['monthlyLogPreview'] = {'learnerId': learner.enrolment_id, 'month': month}
    record = _review_instance_calendar_record(instance_row)
    if record and record.event_key and (record.meeting_link or record.graph_web_link):
        definition["calendarMeeting"] = {
            "eventKey": record.event_key,
            "source": record.event_type,
            "status": record.status,
            "meetingLink": record.meeting_link or "",
            "graphWebLink": record.graph_web_link or "",
        }
    source = _review_instance_meeting_summary_source(instance_row, definition)
    if source is not None:
        definition["meetingSummarySource"] = source
    return definition


def _imported_review_definition(owner_email: str, event_key: str, *, preview_only=False, pdf_only=False, learners=None) -> dict | None:
    """Adapt one owned Aptem review to the native form-definition contract.

    Summary-only imports remain read-only. An admin view-as may preview an
    approved template without creating an overlay. Imports with a real form
    can store LMS-local answers without changing the original Aptem data.
    ``event_key`` is the same stable identity used by the timetable row.
    """
    prefix = "imported-review:"
    if not event_key.startswith(prefix):
        return None
    aptem_review_id = clean_text(event_key[len(prefix):])
    if not aptem_review_id:
        return None

    # Review form reads and post-save responses need owned identity and booking
    # fields, not the dashboard's full KSB/training-plan evidence prefetch.
    learners = fetch_caseload_timetable_profiles(owner_email) if learners is None else learners
    aptem_by_profile, conflicts = resolve_effective_aptem_ids(learners)
    eligible_ids = sorted(
        profile_id for profile_id in aptem_by_profile
        if profile_id not in conflicts
    )
    if not eligible_ids:
        return None

    requested_overlay = ImportedReviewInstance.objects.filter(
        owner_email__iexact=owner_email.strip().casefold(), event_key=event_key,
    ).first()
    linked_source_id = getattr(requested_overlay, "source_review_id", None)
    use_internal_id = isinstance(linked_source_id, int) and linked_source_id > 0
    identity_column = "id" if use_internal_id else "aptem_review_id"
    identity_value = linked_source_id if use_internal_id else aptem_review_id
    query = f'''
        SELECT id, learner_id, aptem_review_id, review_name, review_type,
               reviewer_name, learner_name, planned_scheduled_date,
               completed_date, status, review_data, extraction_status, last_error
        FROM "Learner".reviews
        WHERE learner_id = ANY(%s) AND {identity_column} = %s
        ORDER BY id
        LIMIT 2
    '''
    connection = connections[get_learner_db_alias()]
    with connection.cursor() as cursor:
        cursor.execute(query, [eligible_ids, identity_value])
        columns = [column[0] for column in cursor.description]
        rows = [dict(zip(columns, row)) for row in cursor.fetchall()]
        if len(rows) != 1:
            return None
        row = rows[0]
        profile_id = int(row["learner_id"])
        if profile_id not in aptem_by_profile:
            return None
        sections = _sections_by_review(cursor, [row["id"]])

    review = _serialize_review(row, sections, historical_presentation=not pdf_only)
    learner = next((item for item in learners if int(item.id) == profile_id), None)
    if learner is None:
        return None
    source_learner_id = clean_text(review.get("aptemLearnerId"))
    if source_learner_id and source_learner_id != str(aptem_by_profile[profile_id]):
        return None

    normalized_sections = sections.get(row["id"]) or []
    form_available = _imported_review_has_usable_form(
        review,
        has_normalized_sections=bool(normalized_sections),
    )
    source_completed = migrated_source_is_completed(review)
    canonical_event_key = f"{prefix}{review['aptemReviewId']}"
    canonical_owner = owner_email.strip().casefold()
    saved_instance = requested_overlay
    if not saved_instance:
        saved_instance = ImportedReviewInstance.objects.filter(
            owner_email__iexact=canonical_owner, learner_profile_id=profile_id, source_review_id=row["id"],
        ).first()
        if not saved_instance and ImportedReviewInstance.objects.filter(
                learner_profile_id=profile_id, source_review_id=row["id"]).first() is not None:
            # A blocked handover must not look like a fresh form that the new
            # Coach can initialize over another owner's continuation/history.
            return None
    source_review_id = getattr(saved_instance, "source_review_id", None)
    overlay_learner_id = getattr(saved_instance, "learner_profile_id", None)
    if saved_instance and isinstance(source_review_id, int):
        if source_review_id != row["id"] or overlay_learner_id != profile_id:
            return None
    if saved_instance and isinstance(overlay_learner_id, int) and overlay_learner_id != profile_id:
        return None
    if saved_instance and isinstance(getattr(saved_instance, "event_key", None), str):
        canonical_event_key = saved_instance.event_key
    snapshot = getattr(saved_instance, "template_snapshot", None)
    # Keep completed LMS forms and their archived correction cycles accessible.
    # Source-only history and drafts without LMS completion remain historical.
    historical_completed = source_completed and not has_lms_completion_history(saved_instance)
    archived_source_only = review.get("modernVisibility") == ABSENT and not saved_instance
    migrated_form = not historical_completed and isinstance(snapshot, dict) and bool(snapshot.get("sections"))
    if migrated_form and not getattr(saved_instance, "source_review_id", None):
        return None
    if pdf_only:
        # PDF generation needs the same caseload, source identity/completion
        # and overlay association gates above, without the form's mutable
        # template/booking controls, live historical progress or RAG lookups.
        return {
            **_review_learner_identity(learner),
            "migratedForm": migrated_form,
            "canReopen": bool(migrated_form and not preview_only
                              and saved_instance.status in {"completed", "awaiting-signature"}),
            "instance": {"id": canonical_event_key, "learnerId": profile_id,
                         "targetDate": review.get("plannedDate") or ""},
            "historicalReview": review,
        }
    family = migrated_review_family(review.get("type"))
    local_programme_key = migrated_programme_key(
        getattr(learner, "programme_id", None), getattr(learner, "programme", None),
    )
    eligible_for_template = bool(
        review.get("modernVisibility") != ABSENT
        and not saved_instance and not historical_completed and (not form_available or family == "PSP")
        and family and bookable_source_status(review.get("status")) and not source_completed
    )
    approved_template = None
    if eligible_for_template:
        # Programme identity selects an override; Global forms only need a
        # supported family. Aptem programme IDs are not LMS programme keys.
        approved_template = resolve_migrated_template(local_programme_key, family)
    can_initialize = bool(eligible_for_template and approved_template and not preview_only)
    no_approved_template = bool(eligible_for_template and not approved_template)
    preview_sections = []
    preview_warnings = []
    preview_error = False
    if preview_only and approved_template:
        try:
            preview_sections, preview_warnings = render_migrated_sections(
                approved_template.definition_json, {},
            )
        except ValueError:
            # An invalid active definition must never be presented as a usable form.
            preview_error = True
    is_template_preview = bool(preview_sections)
    form_available = form_available or migrated_form or is_template_preview
    summary_only = not form_available
    saved_answers = (
        saved_instance.answers
        if not historical_completed and saved_instance and isinstance(saved_instance.answers, dict)
        else {}
    )
    review_type = clean_text(review.get("type"))
    monthly_types = {clean_text(value).casefold() for value in REVIEW_TYPES["monthly-coaching"]}
    review_type_code = ("aptem_psp" if family == "PSP" else
                        "aptem_mcm" if review_type.casefold() in monthly_types else "aptem_progress_review")
    is_mcm = review_type_code == "aptem_mcm"

    adapted_sections = []
    for section_index, section in enumerate((review.get("sections") or []) if form_available else []):
        section_id = str(section.get("id") or f"{row['id']}:{section_index}")
        fields = [
            _imported_review_field(field, section_id=section_id, index=index, historical=historical_completed)
            for index, field in enumerate(section.get("fields") or [])
            if isinstance(field, dict)
        ]
        display_index = len(fields)
        for table_index, table in enumerate(section.get("tables") or []):
            table_payload = table if isinstance(table, dict) else {"rows": table}
            table_rows = table_payload.get("rows") or table
            fields.append({
                "id": f"aptem-table:{section_id}:{table_index}",
                "title": clean_text(table_payload.get("title")) or "Imported table",
                "fieldType": "title_description",
                "required": False,
                "displayOrder": display_index + table_index,
                "configuration": {
                    "imported": True,
                    "importedTable": table_rows,
                    "description": json.dumps(table_rows, ensure_ascii=False, default=str),
                },
                "parentFieldId": None,
                "conditionValue": None,
                "yesFields": [],
                "noFields": [],
            })
        section_title = clean_text(section.get("name")) or "Review section"
        raw_text = clean_text(section.get("rawText"))
        # An Aptem MCM section's raw text is the verbatim text dump of the same
        # label/value pairs already shown as its questions; repeating it as a
        # display card duplicated every answer. Keep it only when it is the
        # section's sole content, labelled with the section it belongs to.
        if raw_text and not (is_mcm and fields):
            fields.append({
                "id": f"aptem-text:{section_id}",
                "title": section_title,
                "fieldType": "title_description",
                "required": False,
                "displayOrder": len(fields),
                "configuration": {"imported": True, "description": raw_text},
                "parentFieldId": None,
                "conditionValue": None,
                "yesFields": [],
                "noFields": [],
            })
        for field in fields:
            if field["id"] in saved_answers:
                field["answer"] = saved_answers[field["id"]]
        adapted_sections.append({
            "id": f"aptem-section:{section_id}",
            "title": section_title,
            "estimatedMinutes": 0,
            "displayOrder": section.get("order") if section.get("order") is not None else section_index,
            "enabled": True,
            "fields": fields,
            **({"historicalPresentation": True} if historical_completed else {}),
            **({"preserveRawText": True} if historical_completed and section.get("preserveRawText") else {}),
        })
    field_warnings = []
    if migrated_form:
        try:
            from coach_api.migrated_template_sync import active_answers
            adapted_sections, field_warnings = render_migrated_sections(
                snapshot, active_answers(snapshot, saved_answers),
                answer_audit=(getattr(saved_instance, "meeting_intelligence", None) or {}).get("answerEdits", {}),
            )
        except ValueError:
            return None
    elif is_template_preview:
        adapted_sections, field_warnings = preview_sections, preview_warnings

    if is_mcm and adapted_sections and not historical_completed and not migrated_form and not is_template_preview:
        def _mcm_sort_key(item):
            index, section = item
            rank = _imported_mcm_section_rank(section["title"])
            unknown = len(_IMPORTED_MCM_SECTION_ORDER)
            return (unknown if rank is None else rank, section["displayOrder"], index)

        adapted_sections = [
            section for _index, section in sorted(enumerate(adapted_sections), key=_mcm_sort_key)
        ]
        for display_order, section in enumerate(adapted_sections):
            section["displayOrder"] = display_order

    target_date = review.get("plannedDate") or review.get("completedDate") or ""
    progress_snapshot = None
    if review_type_code == "aptem_progress_review":
        progress_snapshot = (
            saved_instance.progress_snapshot if migrated_form
            else _imported_review_progress_snapshot(learner, review, calculated_by=owner_email)
        )
    signatures = {
        role: {"required": False, "signed": False, "signedBy": None, "signedName": None, "signedAt": None, "signature": None}
        for role in review_domain_instance_rules.SIGNATURE_ROLES
    }
    if migrated_form and saved_instance:
        from coach_api.migrated_completion import signature_states
        signatures = signature_states(saved_instance)
    instance_status = (
        clean_text(review.get("status")) or CoachCalendarEvent.STATUS_NOT_SCHEDULED
        if summary_only or historical_completed or is_template_preview or archived_source_only
        else saved_instance.status if saved_instance else ImportedReviewInstance.STATUS_IN_PROGRESS
    )
    instance_completed_at = (
        review.get("completedDate")
        if summary_only or historical_completed or is_template_preview or archived_source_only
        else saved_instance.completed_at.isoformat() if saved_instance and saved_instance.completed_at else None
    )
    definition = {
        **_review_learner_identity(learner),
        **({"programme": review["historicalProgramme"]} if historical_completed and review.get("historicalProgramme") else {}),
        "readOnly": preview_only or summary_only or historical_completed or archived_source_only or (family == "PSP" and not migrated_form) or (
            migrated_form and saved_instance.status not in MIGRATED_EDITABLE_STATUSES
        ),
        "source": "aptem",
        "formAvailable": form_available,
        "summaryOnly": summary_only,
        "migratedForm": migrated_form,
        "canReopen": bool(migrated_form and not preview_only
                          and saved_instance.status in {"completed", "awaiting-signature"}),
        "previewOnly": is_template_preview,
        "noApprovedMigratedTemplate": no_approved_template,
        "migratedPreviewError": preview_error,
        "canInitialize": can_initialize,
        "migratedTemplateResolution": (
            {"resolved_template_id": getattr(saved_instance, "migrated_template_id", None),
             "resolved_scope": (snapshot.get("templateSource") or {}).get("scope", "PROGRAMME"),
             "review_family": family, "uses_snapshot": True}
            if migrated_form else resolution_metadata(approved_template, family)
        ),
        "migratedProgrammeKey": local_programme_key if can_initialize or migrated_form or is_template_preview else None,
        "sourceStatus": clean_text(row.get("status")) or review.get("status"),
        "localStatus": saved_instance.status if saved_instance else None,
        "fieldWarnings": field_warnings,
        "instance": {
            "id": canonical_event_key,
            "reviewTemplateId": "",
            "learnerId": profile_id,
            "programmeId": clean_text(getattr(learner, "programme_id", None)),
            "occurrenceNumber": None if migrated_form or can_initialize or is_template_preview else 1,
            "targetDate": target_date,
            "status": instance_status,
            "startedAt": None,
            "completedAt": instance_completed_at,
        },
        "template": {
            "id": "",
            "name": (clean_text(snapshot.get("name")) if migrated_form else "")
                    or (clean_text(approved_template.name) if is_template_preview else "")
                    or clean_text(review.get("name")) or review_type or "Imported review",
            "reviewTypeCode": review_type_code,
            "reviewFamily": family,
            "topic": clean_text(review.get("name")),
            "signatures": {role: signatures[role]["required"] for role in review_domain_instance_rules.SIGNATURE_ROLES},
            "visibleTo": {role: role == "advisor" for role in review_domain_instance_rules.SIGNATURE_ROLES},
            "recurrence": {"interval": 0, "unit": "none"},
            "notifications": {},
            "allowEditingPriorDays": 0,
        },
        "sections": adapted_sections,
        "signatures": signatures,
        "manualOverride": None,
        "progressSnapshot": progress_snapshot,
        "ragHistory": (
            review_application_instance_progress.progress_review_rag_history(profile_id)
            if progress_snapshot is not None
            else []
        ),
        "historicalReview": review,
    }
    if migrated_form and review_type_code == 'aptem_mcm' and signatures['advisor']['signed']:
        from coach_api import mcm_monthly_log
        definition['coachMonthlyLog'] = mcm_monthly_log.status(profile_id, target_date)
    if migrated_form and review_type_code == 'aptem_mcm' and learner.enrolment_id:
        from coach_api.mcm_monthly_log import reporting_month
        month = reporting_month(target_date)
        if month:
            definition['monthlyLogPreview'] = {'learnerId': learner.enrolment_id, 'month': month}
    if migrated_form:
        from coach_api.migrated_summary_binding import answer_version
        from coach_api.migrated_review_planning import planning_fields, planning_response
        if planning_fields(snapshot.get('sections'), family):
            definition['reviewPlanning'] = planning_response(saved_instance, family)
        from coach_api.migrated_summary_generation import summary_binding_response
        from coach_api.migrated_progress import calculation_available
        definition["progressVersion"] = answer_version(saved_instance)
        definition["canCalculateProgress"] = calculation_available(
            saved_instance, family, local_programme_key,
        )
        definition["summaryBinding"] = summary_binding_response(saved_instance)
        from coach_api.progress_review_completion import presentation as progress_completion_presentation
        definition['progressReviewCompletion'] = progress_completion_presentation(saved_instance)
        from coach_api.migrated_template_sync import snapshot_state
        definition["templateSync"] = snapshot_state(saved_instance)
        definition["answerVersion"] = answer_version(saved_instance)
        definition["bookingAdoptionVersion"] = _migrated_booking_adoption_version(saved_instance)
        from coach_api.migrated_reopening import revision_number, history as migrated_revision_history
        definition["reviewRevision"] = revision_number(saved_instance)
        definition["reopenHistory"] = migrated_revision_history(saved_instance)
        pdf_ready = saved_instance.status == ImportedReviewInstance.STATUS_COMPLETED
        definition["pdf"] = {
            "available": pdf_ready,
            "reason": "" if pdf_ready else "Available after completion.",
            "source": "lms-migrated",
        }
    else:
        definition["pdf"] = {
        "available": True,
        "reason": "",
        "source": "aptem",
        }
    if not source_completed and (migrated_form or can_initialize or is_template_preview):
        from coach_api.review_sources import booking_for_imported_review, ReviewIdentityConflict
        booking_conflict = False
        try:
            calendar = booking_for_imported_review(learner, review, saved_instance)
        except ReviewIdentityConflict:
            calendar = None
            booking_conflict = True
        booking_template = getattr(saved_instance, "migrated_template", None) if saved_instance else None
        from coach_api.review_followup import follows_booking
        followup = bool(saved_instance and follows_booking(saved_instance, calendar))
        association_valid = bool(
            calendar and (calendar.owner_email.casefold() == canonical_owner or followup)
            and (calendar.event_key != canonical_event_key or (not calendar.review_instance_id and not calendar.review_template_id))
            and calendar.event_type == migrated_booking_event_type(family)
        )
        booked = bool(
            association_valid and calendar.sync_state == CoachCalendarEvent.SYNC_SYNCED
            and calendar.graph_event_id and calendar_record_has_launch_url(calendar)
            and calendar.status in {CoachCalendarEvent.STATUS_SCHEDULED, CoachCalendarEvent.STATUS_IN_PROGRESS}
        )
        from coach_api.reviews.application.reschedule_eligibility import can_reschedule
        from learner_api.booking_calendar import booking_calendar_payload
        definition["bookingCalendar"] = booking_calendar_payload()
        from coach_api.booking_reservations import review_occupies_slot
        definition["booking"] = {
            **({"followupOnly": True} if followup else {}),
            "reserved": bool(association_valid and review_occupies_slot(calendar)),
            "booked": booked,
            "conflict": booking_conflict or bool(calendar and not association_valid),
            "canReschedule": bool(
                not followup and review.get("modernVisibility") != ABSENT
                and bookable_source_status(review.get("status"))
                and association_valid and not booking_conflict and not preview_only
                and migrated_form and booking_template
                and snapshot_assignment_valid(saved_instance, family, local_programme_key)
                and can_reschedule(saved_instance, calendar, family=family,
                                   source_status=review.get("status"))
            ),
            "canAttach": bool(
                not followup and booked and bookable_source_status(review.get("status"))
                and migrated_form and saved_instance and booking_template
                and snapshot_assignment_valid(saved_instance, family, local_programme_key)
                and (saved_instance.status == ImportedReviewInstance.STATUS_NOT_SCHEDULED
                     or (saved_instance.status == ImportedReviewInstance.STATUS_IN_PROGRESS
                         and calendar.event_key != canonical_event_key))
                and not preview_only
            ),
            "canBook": bool(
                not followup and review.get("modernVisibility") != ABSENT
                and bookable_source_status(review.get("status"))
                and migrated_form and saved_instance and booking_template
                and snapshot_assignment_valid(saved_instance, family, local_programme_key)
                and saved_instance.status in {
                    ImportedReviewInstance.STATUS_NOT_SCHEDULED,
                    ImportedReviewInstance.STATUS_SCHEDULED,
                    ImportedReviewInstance.STATUS_IN_PROGRESS,
                } and not booked and not preview_only and not booking_conflict and (not calendar or association_valid)
            ),
            "eventKey": calendar.event_key if association_valid else None,
            "scheduledDate": calendar.scheduled_date.isoformat() if association_valid and calendar.scheduled_date else None,
            "scheduledTime": format_time_value(calendar.scheduled_time) if association_valid and calendar.scheduled_time else None,
            "durationMinutes": calendar.duration_minutes if association_valid else None,
            "meetingLink": calendar.meeting_link if booked else None,
            "syncState": calendar.sync_state if association_valid else None,
        }
    from coach_api.support.domain.personal_support_plan import is_personal_support_plan
    from coach_api.support.application.support_booking import booking_state
    if is_personal_support_plan(review.get("type")):
        from learner_api.booking_calendar import booking_calendar_payload
        definition["bookingCalendar"] = booking_calendar_payload()
        _calendar, definition["booking"] = booking_state(
            canonical_owner, learner, review, saved_instance, preview_only=preview_only,
        )
    from coach_api.review_sources import booking_for_imported_review, ReviewIdentityConflict
    try:
        cancellable = booking_for_imported_review(learner, review, saved_instance)
    except ReviewIdentityConflict:
        cancellable = None
    # A read-only view-as still shows whether the assigned coach has this action.
    # coach_access_required continues to reject view-as writes server-side.
    definition["canCancelMeeting"] = bool(
        cancellable
        and family in {"MCM", "PR", "PR_SKILLS_RADAR", "PSP"}
        and clean_email(cancellable.owner_email) == canonical_owner
        and not cancellable.review_instance_id and not cancellable.review_template_id
        and cancellable.sync_state in {CoachCalendarEvent.SYNC_SYNCED, CoachCalendarEvent.SYNC_FAILED}
        and cancellable.graph_event_id and cancellable.scheduled_date and cancellable.scheduled_time
    )
    return definition
