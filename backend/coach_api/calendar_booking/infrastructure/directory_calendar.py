"""Fill booked coaching meetings omitted by the bounded dashboard preview.

This read never books/syncs meetings or refreshes dashboard read models. The
normal timetable resolver retains imported-review identity and access scope.
"""
import json
from collections import defaultdict

from django.db.models.functions import Lower, Trim

from coach_api.models import CoachCalendarEvent


def _event_identities(event):
    return {
        (kind, str(event[field])) for field, kind in (
            ('eventKey', 'key'), ('calendarEventKey', 'key'),
            ('calendarEventId', 'id'), ('operationId', 'operation'),
        ) if event.get(field)
    }


def merge_calendar_events(preview, bookings):
    """Keep review identity while overlaying a newer copy of the same booking."""
    result = [dict(event) for event in preview]
    for event in bookings:
        identities = _event_identities(event)
        match = next((index for index, current in enumerate(result)
                      if identities & _event_identities(current)), None)
        if match is None:
            result.append(dict(event))
        else:
            previous = result[match]
            result[match] = {**previous, **event, 'eventKey': previous.get('eventKey') or event.get('eventKey')}
    return result


def missing_booking_owners(coach_emails, rows, start_date, end_date):
    """Compare durable booking identities, never titles, dates or learner IDs."""
    represented = {email: set() for email in coach_emails}
    for email, _refreshed, event in rows:
        if email not in represented:
            continue
        if isinstance(event, str):
            try:
                event = json.loads(event)
            except (TypeError, ValueError):
                continue
        if not isinstance(event, dict):
            continue
        represented[email].update(
            (field, str(event[field])) for field in
            ('eventKey', 'calendarEventKey', 'calendarEventId', 'operationId') if event.get(field)
        )
    bookings = (CoachCalendarEvent.objects.annotate(
                    owner_key=Lower(Trim('owner_coach__email')),
                )
                .filter(owner_key__in=sorted(coach_emails),
                        scheduled_date__range=(start_date, end_date), scheduled_time__isnull=False)
                .exclude(graph_event_id='').exclude(status='cancelled').exclude(sync_state='cancelled')
                .values_list('owner_key', 'event_key', 'id', 'operation_id'))
    missing = set()
    for owner, key, record_id, operation_id in bookings:
        identities = {('eventKey', key), ('calendarEventKey', key),
                      ('calendarEventId', str(record_id)), ('operationId', str(operation_id))}
        if owner in represented and not represented[owner].intersection(identities):
            missing.add(owner)
    return missing


def read_missing_bookings(coach_emails, rows, start_date, end_date):
    """Project preview-missing durable bookings with one canonical bulk read.

    The old fallback rebuilt a complete timetable once for every affected
    coach.  Apart from being needlessly sequential, that re-read the same
    learner/review/curriculum sources many times and allowed one coach's
    legacy row to make the whole directory calendar fail.  Durable calendar
    bookings already contain the authoritative appointment identity and slot;
    load them once, hydrate their canonical learner rows once, and reuse the
    normal event serializer in bulk.
    """
    from coach_api.reviews.infrastructure.templates import (
        review_titles_by_template,
        review_type_fields_by_template,
    )
    from coach_api.timetable.application.events import build_catchup_calendar_event
    from learner_api.models import LearnerProfile
    from coach_api.meeting_outcomes import annotate_meeting_outcomes

    represented = {email: set() for email in coach_emails}
    for email, _refreshed, event in rows:
        if email not in represented:
            continue
        if isinstance(event, str):
            try:
                event = json.loads(event)
            except (TypeError, ValueError):
                continue
        if not isinstance(event, dict):
            continue
        represented[email].update(
            (field, str(event[field])) for field in
            ('eventKey', 'calendarEventKey', 'calendarEventId', 'operationId') if event.get(field)
        )

    bookings = list(
        CoachCalendarEvent.objects.select_related('owner_coach').annotate(
            owner_key=Lower(Trim('owner_coach__email')),
        ).filter(
            owner_key__in=sorted(coach_emails),
            scheduled_date__range=(start_date, end_date),
            scheduled_time__isnull=False,
        ).exclude(graph_event_id='').exclude(status='cancelled').exclude(sync_state='cancelled')
        .order_by('scheduled_date', 'scheduled_time', 'id')
    )
    missing = []
    for record in bookings:
        owner = record.owner_key
        identities = {
            ('eventKey', record.event_key),
            ('calendarEventKey', record.event_key),
            ('calendarEventId', str(record.pk)),
            ('operationId', str(record.operation_id)),
        }
        if owner in represented and not represented[owner].intersection(identities):
            missing.append(record)
    if not missing:
        return {}

    learner_ids = {record.learner_profile_id for record in missing}
    profiles = {
        profile.id: profile
        for profile in LearnerProfile.objects.filter(id__in=sorted(learner_ids)).select_related(
            'programme_record', 'cohort_record', 'group_record',
        ).only(
            'id', 'full_name', 'email', 'learner_type', 'enrolment_id',
            'programme_record__name', 'cohort_record__cohort_name', 'group_record__group_name',
        )
    }
    template_ids = {record.review_template_id for record in missing if record.review_template_id}
    review_types = review_type_fields_by_template(template_ids)
    review_titles = review_titles_by_template(template_ids)
    result = defaultdict(list)
    all_events = []
    for record in missing:
        event = build_catchup_calendar_event(
            record,
            owner_name=record.owner_name,
            learner=profiles.get(record.learner_profile_id),
            review_type_fields=review_types,
            review_titles=review_titles,
        )
        result[record.owner_key].append(event)
        all_events.append(event)
    annotate_meeting_outcomes(all_events)
    return dict(result)
