"""Review type codes, the calendar event type each review becomes, and review anchor reasons. Pure: no Django, DB or Graph."""

from coach_api.shared.domain.values import clean_text


# Curriculum review_types.code values -- the Curriculum-side classification
# every Review template carries. Coach never matches a Review by its display
# name: a Review named "Monthly Learner Catch-up" whose TYPE is Monthly
# Coaching Meeting still routes to the MCR bucket, and renaming it changes
# nothing. These codes say "which of these two Coach pages" and nothing about
# a Review's business rules -- recurrence, questions, signatures and
# eligibility all come from the template itself.
REVIEW_TYPE_CODE_MCM = "mcm"


REVIEW_TYPE_CODE_PROGRESS_REVIEW = "progress_review"


# Every Curriculum Review of any other type -- a custom type a curriculum
# admin created, or a template not yet classified -- still belongs on the
# calendar, under this generic event type. It is a routing bucket only, and
# it deliberately leaves the two filters above untouched.
GENERIC_REVIEW_EVENT_TYPE = "review"


REVIEW_TYPE_EVENT_TYPES = {
    REVIEW_TYPE_CODE_MCM: "mcr",
    REVIEW_TYPE_CODE_PROGRESS_REVIEW: "progress-review",
}


# Only these event buckets are allowed to carry a Curriculum Review template.
# Booked sessions such as catch-up and student-support are separate workflows;
# a stale or malformed review_template_id on one of those rows must not turn it
# into a Review when it is serialized for the timetable.
CURRICULUM_REVIEW_EVENT_TYPES = frozenset({"mcr", "progress-review", GENERIC_REVIEW_EVENT_TYPE})


def review_event_type_for_type_code(review_type_code: str | None) -> str:
    """Which calendar bucket a Review's occurrences appear under, decided by
    its Review Type code alone.

    Lossy on purpose -- it exists to keep the two dedicated Coach pages
    working. Anything that needs to tell one custom Review Type from another
    reads the review_type_* fields instead (see review_type_event_fields).
    """
    return REVIEW_TYPE_EVENT_TYPES.get(clean_text(review_type_code).lower(), GENERIC_REVIEW_EVENT_TYPE)


def review_type_event_fields(review_type: dict | None) -> dict:
    """The Review Type block every review-driven Coach calendar event carries.

    Same four fields, same meanings, as the learner calendar sends (see
    learner_api.calendar._review_type_fields) so one frontend helper can
    bucket both:

        reviewTypeId        stable filter identity
        reviewTypeCode      stable routing code ('mcm', 'career_review', ...)
        reviewTypeName      the FILTER label -- never the card title, which
                            stays review_templates.name
        reviewTypeIsSystem  orders system types ahead of custom ones without
                            matching a code literal

    All four are None/False for a legacy occurrence whose template has no
    Review Type, which the frontend keeps in a generic "Review" bucket.
    """
    review_type = review_type or {}
    return {
        "reviewTypeId": clean_text(review_type.get("reviewTypeId")) or None,
        "reviewTypeCode": clean_text(review_type.get("reviewTypeCode")) or None,
        "reviewTypeName": clean_text(review_type.get("reviewTypeName")) or None,
        "reviewTypeIsSystem": bool(review_type.get("reviewTypeIsSystem")),
    }


# Last-resort wording for an occurrence whose Curriculum template could not be
# read at all. Every normal event takes its title from review_templates.name.
EVENT_TYPE_FALLBACK_TITLES = {
    "mcr": "Monthly Coaching",
    "progress-review": "Progress Review",
    GENERIC_REVIEW_EVENT_TYPE: "Review",
}


# Why a learner could not be anchored for Review recurrence. One vocabulary
# shared by the debug diagnostics, the timetable's diagnostic counts and the
# audit_review_anchor_dates command, so a reason string never has to be
# re-spelled at a call site.
REVIEW_ANCHOR_MISSING_ROW = "missing_created_users_row"


REVIEW_ANCHOR_MISSING_START = "missing_start_date"


REVIEW_ANCHOR_INVALID_START = "invalid_start_date"


def _latest_completed_review_date(reviews: list[dict]) -> str | None:
    """The latest completed imported review date, never a future planned date."""
    dates = [
        clean_text(review.get("completedDate"))
        for review in reviews
        if clean_text(review.get("status")).casefold() == "completed"
        and clean_text(review.get("completedDate"))
    ]
    return max(dates) if dates else None
