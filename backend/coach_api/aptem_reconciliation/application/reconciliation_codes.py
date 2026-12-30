"""The review families, summary keys and reason codes of the Aptem review reconciliation
preview, with the code chosen for a classification and the date helpers it shows.
"""
from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

from django.conf import settings
from learner_api.review_history import REVIEW_TYPES


PR = "progress_review"
MCM = "mcm"
FAMILIES = {
    **{name.casefold(): PR for name in REVIEW_TYPES["progress-review"]},
    **{name.casefold(): MCM for name in REVIEW_TYPES["monthly-coaching"]},
}
SUMMARY_KEYS = {
    "HISTORICAL_COMPLETED": "historicalCompleted",
    "PROTECTED_AWAITING_SIGNATURE": "protectedAwaitingSignature",
    "PROTECTED_IN_PROGRESS": "protectedInProgress",
    "FUTURE_SCHEDULED_READY_FOR_ADOPTION": "scheduledReady",
    "FUTURE_SCHEDULED_NATIVE_ALREADY_EXISTS": "scheduledNativeExists",
    "FUTURE_SCHEDULED_BOOKING_UNRESOLVED": "scheduledBookingUnresolved",
    "FUTURE_SCHEDULED_OCCURRENCE_UNRESOLVED": "scheduledOccurrenceUnresolved",
    "FUTURE_NOT_SCHEDULED_READY_FOR_NATIVE": "notScheduledReady",
    "NATIVE_ALREADY_EXISTS": "nativeAlreadyExists",
    "CONFLICT": "conflicts",
    "MISSING_RECURRENCE_INPUT": "missingInputs",
    "UNSUPPORTED": "unsupported",
}
REASON_DETAILS = {
    "MISSING_ENROLMENT_SOURCE": "No enrolment.Created_users row resolves from this learner profile.",
    "MISSING_START_DATE": "The authoritative enrolment.Created_users.Learner_start_date is empty.",
    "INVALID_START_DATE": "The authoritative Learner_start_date cannot be parsed.",
    "MISSING_CURRICULUM_PROGRAMME": "The learner programme does not resolve to a Curriculum programme.",
    "MISSING_WINDOW_START": "Neither the enrolment schedule start nor its learner-profile mirror is available.",
    "MISSING_WINDOW_END": "Neither the enrolment schedule end nor its learner-profile mirror is available.",
    "INVALID_SCHEDULE_WINDOW": "The schedule end is not after its start.",
    "NO_APPLICABLE_NATIVE_REVIEW_TEMPLATE": "No enabled PR/MCM template applies to this learner's placement and status.",
    "MISSING_FAMILY_TEMPLATE": "No applicable enabled native template exists for this imported review family.",
    "CONFLICT_TEMPLATE_AMBIGUOUS": "More than one applicable native template exists for this review family.",
    "CONFLICT_OCCURRENCE_AMBIGUOUS": "More than one expected native occurrence is a candidate.",
    "CONFLICT_DATE_ONLY_MATCH": "The dates agree, but no durable or proven one-to-one occurrence identity links them.",
    "OCCURRENCE_UNRESOLVED": "No canonical native occurrence can be established for this imported review.",
    "BOOKING_UNRESOLVED": "A scheduled import has no durably identified existing calendar booking.",
    "CONFLICT_CALENDAR_ASSOCIATION": "Existing calendar and native review associations disagree or are duplicated.",
    "CONFLICT_OWNERSHIP": "The booking, native instance, or imported Aptem identity does not belong to this learner and coach.",
    "CONFLICT_MULTIPLE_NATIVE_OCCURRENCES": "Multiple native instances carry the same canonical occurrence identity.",
    "CONFLICT_MULTIPLE_IMPORTED_REVIEWS": "Multiple imported reviews claim one canonical occurrence identity.",
    "CONFLICT_IMPORT_FAMILY": "An unresolved imported review in this family may own this native occurrence.",
    "CONFLICT_PAST_OR_UNSUPPORTED_STATUS": "The imported status or planned date cannot enter future reconciliation.",
    "HISTORICAL_COMPLETED": "Completed Aptem history remains imported and immutable.",
    "PROTECTED_AWAITING_SIGNATURE": "An Aptem submission is awaiting signatures and is not eligible for adoption.",
    "PROTECTED_IN_PROGRESS": "Aptem work is in progress and is not eligible for adoption.",
    "NATIVE_ALREADY_EXISTS": "The canonical native occurrence already has an instance.",
    "UNSUPPORTED_IMPORT_TYPE": "This imported review type is outside the supported PR/MCM families.",
}
REASON_CODES = {
    "missing_created_users_row": "MISSING_ENROLMENT_SOURCE",
    "missing_start_date": "MISSING_START_DATE",
    "invalid_start_date": "INVALID_START_DATE",
    "missing_curriculum_programme": "MISSING_CURRICULUM_PROGRAMME",
    "missing_window_start": "MISSING_WINDOW_START",
    "missing_window_end": "MISSING_WINDOW_END",
    "invalid_schedule_window": "INVALID_SCHEDULE_WINDOW",
    "no_applicable_native_review_template": "NO_APPLICABLE_NATIVE_REVIEW_TEMPLATE",
    "missing_family_template": "MISSING_FAMILY_TEMPLATE",
    "multiple_applicable_native_templates": "CONFLICT_TEMPLATE_AMBIGUOUS",
    "multiple_candidate_occurrences": "CONFLICT_OCCURRENCE_AMBIGUOUS",
    "no_durable_occurrence_mapping": "OCCURRENCE_UNRESOLVED",
    "booking_not_identified": "BOOKING_UNRESOLVED",
    "calendar_native_identity_conflict": "CONFLICT_CALENDAR_ASSOCIATION",
    "calendar_occurrence_not_expected": "CONFLICT_CALENDAR_ASSOCIATION",
    "calendar_review_instance_missing_or_manual": "CONFLICT_CALENDAR_ASSOCIATION",
    "native_calendar_association_conflict": "CONFLICT_CALENDAR_ASSOCIATION",
    "conflicting_native_or_calendar_rows": "CONFLICT_CALENDAR_ASSOCIATION",
    "unlinked_existing_booking": "CONFLICT_CALENDAR_ASSOCIATION",
    "multiple_exact_bookings_or_occurrences": "CONFLICT_CALENDAR_ASSOCIATION",
    "booking_ownership_mismatch": "CONFLICT_OWNERSHIP",
    "aptem_learner_identity_conflict": "CONFLICT_OWNERSHIP",
    "multiple_native_instances": "CONFLICT_MULTIPLE_NATIVE_OCCURRENCES",
    "multiple_imported_reviews": "CONFLICT_MULTIPLE_IMPORTED_REVIEWS",
    "unreconciled_imported_family": "CONFLICT_IMPORT_FAMILY",
    "historical_import_date_collision": "CONFLICT_DATE_ONLY_MATCH",
    "unsupported_status_or_past_open_review": "CONFLICT_PAST_OR_UNSUPPORTED_STATUS",
}


def _reason_code(classification, reason, *, candidate_count=0):
    if reason == "no_durable_occurrence_mapping":
        return "CONFLICT_DATE_ONLY_MATCH" if candidate_count == 1 else "OCCURRENCE_UNRESOLVED"
    return REASON_CODES.get(reason) or {
        "HISTORICAL_COMPLETED": "HISTORICAL_COMPLETED",
        "PROTECTED_AWAITING_SIGNATURE": "PROTECTED_AWAITING_SIGNATURE",
        "PROTECTED_IN_PROGRESS": "PROTECTED_IN_PROGRESS",
        "FUTURE_SCHEDULED_BOOKING_UNRESOLVED": "BOOKING_UNRESOLVED",
        "FUTURE_SCHEDULED_OCCURRENCE_UNRESOLVED": "OCCURRENCE_UNRESOLVED",
        "FUTURE_SCHEDULED_NATIVE_ALREADY_EXISTS": "NATIVE_ALREADY_EXISTS",
        "NATIVE_ALREADY_EXISTS": "NATIVE_ALREADY_EXISTS",
        "UNSUPPORTED": "UNSUPPORTED_IMPORT_TYPE",
    }.get(classification, "OCCURRENCE_UNRESOLVED")


def _iso(value):
    return value.isoformat() if hasattr(value, "isoformat") else value or None


def _imported_date(value, fallback):
    if isinstance(value, datetime):
        return _iso(value.astimezone(ZoneInfo(settings.TIME_ZONE)).date()) if value.tzinfo else _iso(value.date())
    return _iso(value) if isinstance(value, date) else fallback
