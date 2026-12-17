"""Which meeting summary belongs to a review instance."""

from coach_api.caseload.infrastructure.profiles import fetch_owner_name
from coach_api.meetings.domain.summaries import MeetingSummaryContext
from coach_api.meetings.domain.summaries import meeting_summary_plain_text
from coach_api.meetings.infrastructure.stored_snapshots import stored_coach_meeting_summary
from coach_api.reviews.application.instances import _review_instance_calendar_record
from coach_api.shared.domain.values import clean_text
from learner_api.models import LearnerProfile
import curriculum_api.review_management.application.instance_definitions as review_application_instance_definitions
import curriculum_api.review_management.domain.classification as review_domain_classification
import curriculum_api.review_management.domain.instance_definitions as review_domain_instance_definitions


# Review types whose explicitly mapped Meeting Summary field may receive the
# transcript-generated suggestion.  The underlying Teams/transcript pipeline
# already supports both event types; this set keeps Review-form exposure
# deliberate and aligned with the Curriculum Form Builder validation.
REVIEW_MEETING_SUMMARY_REVIEW_TYPES = {
    review_domain_classification.REVIEW_TYPE_CODE_MCM,
    review_domain_classification.REVIEW_TYPE_CODE_PROGRESS_REVIEW,
}


def _review_instance_meeting_summary_context(instance_row) -> MeetingSummaryContext:
    """Recap prompt metadata for a Review with no linked Teams meeting.

    The linked calendar row normally carries the learner and coach names. A
    meeting held outside Teams has no such row, so the same three facts come
    from the instance itself. Read-only, and it never stands in for the
    calendar row anywhere else -- only the prompt's labels are involved.
    """
    learner = LearnerProfile.objects.filter(pk=instance_row.get("learner_id")).first()
    coach_email = clean_text(instance_row.get("coach_email"))
    return MeetingSummaryContext(
        review_template_id=clean_text(instance_row.get("review_template_id")) or None,
        learner_name=(
            clean_text(getattr(learner, "full_name", ""))
            or clean_text(getattr(learner, "username", ""))
        ),
        owner_name=fetch_owner_name(coach_email, fallback="") if coach_email else "",
    )


def _review_instance_meeting_summary_source(instance_row, definition=None):
    """Stored-only coach suggestion for one mapped MCM/Progress Review field.

    This helper never contacts Graph or OpenAI. The formal answer remains on
    the field inside ``definition['sections']`` and always wins in the client.
    """
    definition = definition or review_application_instance_definitions.review_instance_form_definition(instance_row)
    if definition.get("template", {}).get("reviewTypeCode") not in REVIEW_MEETING_SUMMARY_REVIEW_TYPES:
        return None
    field = review_domain_instance_definitions.meeting_summary_field(definition)
    if not field:
        return None
    source = {
        "fieldId": field.get("id"),
        "status": "unavailable",
        "summaryText": "",
        "generatedAt": None,
        "editedAt": None,
        "message": "No stored AI Meeting Summary is available yet.",
    }
    record = _review_instance_calendar_record(instance_row)
    if not record:
        return source
    stored = stored_coach_meeting_summary(record)
    if not stored:
        return source
    status = clean_text(stored.get("status")) or "ready"
    source.update({
        "status": status,
        "generatedAt": stored.get("generatedAt"),
        "editedAt": stored.get("editedAt"),
        "message": (
            "Meeting Summary generation failed. The formal Review answer was not changed."
            if status == "failed"
            else ""
        ),
    })
    if status in {"ready", "edited"}:
        source["summaryText"] = meeting_summary_plain_text(stored.get("summary") or {})
    return source
