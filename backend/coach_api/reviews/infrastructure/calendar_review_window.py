"""Select a calendar window before hydrating imported reviews and their forms.

Only identity/date headers are read outside the window, to retain the existing
whole-plan numbering and duplicate/source checks. No cache, writes or workers.
"""
from dataclasses import dataclass

from django.db import connections
from django.db.models import Q


@dataclass
class ReviewWindow:
    sequences: dict
    contributors: set


def select_headers(headers, aptem_by_profile, *, start, end, moved_ids=(), moved_keys=()):
    from learner_api.review_history import _iso_date, REVIEW_TYPES
    from coach_api.review_sources import number_imported_events

    monthly = {value.casefold() for value in REVIEW_TYPES['monthly-coaching']}
    seen, contributors, events = set(), set(), []
    for row in headers:
        profile_id = int(row['learner_id'])
        key = str(row['aptem_review_id'] or '').strip()
        source_id = str(row['source_learner_id'] or '').strip()
        if (profile_id not in aptem_by_profile or not key or key in seen
                or (source_id and source_id != str(aptem_by_profile[profile_id]))):
            continue
        planned = _iso_date(row['planned_scheduled_date'] or row['fallback_planned'])
        completed = _iso_date(row['completed_date'] or row['fallback_completed'])
        if not (planned or completed):
            continue
        seen.add(key)
        contributors.add(profile_id)
        events.append({'learnerId': str(profile_id), 'reviewId': str(row['id']),
            'aptemReviewId': key, 'sourcePlannedDate': planned, 'sourceCompletedDate': completed,
            'source': 'mcr' if str(row['review_type']).strip().casefold() in monthly else 'progress-review'})
    moved_ids, moved_keys = set(moved_ids), set(moved_keys)
    lower, upper = start.isoformat(), end.isoformat()
    sequences = {}
    for event in number_imported_events(events):
        # overlay_calendar_record displays the planned/target date, even for a
        # completed source review. A saved booking can move it into/out of range.
        day = event['sourcePlannedDate'] or event['sourceCompletedDate']
        review_id = int(event['reviewId'])
        if lower <= day <= upper or review_id in moved_ids or 'imported-review:' + event['aptemReviewId'] in moved_keys:
            sequences[review_id] = event['sequence']
    return ReviewWindow(sequences, contributors)


def moved_review_links(profiles, *, start, end):
    from coach_api.models import CoachCalendarEvent, ImportedReviewInstance
    from coach_api.reconciliation_links import active_links

    profile_ids = {int(row.id) for row in profiles}
    # Preserve the legacy booking ID space; linked_booking still verifies the
    # exact learner kind/enrolment/review tuple before accepting any association.
    legacy_ids = {int(row.enrolment_id) for row in profiles if row.enrolment_id}
    bookings = list(CoachCalendarEvent.objects.filter(
        learner_profile_id__in=profile_ids | legacy_ids, scheduled_date__range=(start, end)
    ).values('id', 'event_key', 'idempotency_key'))
    if not bookings:
        return set(), set()
    keys = {row['event_key'] for row in bookings}
    ids = set()
    for row in bookings:
        parts = (row['idempotency_key'] or '').split(':')
        if len(parts) == 6 and parts[0] == 'learner-book' and parts[1] in {'mcm', 'progress-review'} and parts[5].isdigit():
            ids.add(int(parts[5]))
    ids.update(ImportedReviewInstance.objects.filter(
        learner_profile_id__in=profile_ids, event_key__in=keys,
        source_review_id__isnull=False).values_list('source_review_id', flat=True))
    ids.update(active_links(calendar_event_id__in=[row['id'] for row in bookings])
               .values_list('source_review_id', flat=True))
    return ids, keys


def imported_review_window(profiles, aptem_by_profile, *, start, end, using):
    ids, keys = moved_review_links(profiles, start=start, end=end)
    # Date/identity headers only: no names, answers, section bodies, signatures,
    # form availability checks or full calendar-event construction for history.
    with connections[using].cursor() as cursor:
        cursor.execute('''SELECT lr.learner_id, lr.id, lr.aptem_review_id, lr.review_type,
            lr.planned_scheduled_date, lr.completed_date,
            CASE WHEN nullif(lr.planned_scheduled_date::text,'') IS NULL
                 THEN lr.review_data #>> '{source_metadata,Planned / Scheduled Date}' END AS fallback_planned,
            CASE WHEN nullif(lr.completed_date::text,'') IS NULL
                 THEN lr.review_data #>> '{source_metadata,Completed Date}' END AS fallback_completed,
            lr.review_data ->> 'aptem_learner_id' AS source_learner_id
            FROM "Learner".reviews lr
            WHERE lr.learner_id=ANY(%s)
              AND nullif(btrim(lr.aptem_review_id),'') IS NOT NULL
              AND nullif(btrim(lr.review_type),'') IS NOT NULL
            ORDER BY coalesce(lr.completed_date,lr.planned_scheduled_date),lr.id''', [sorted(aptem_by_profile)])
        columns = [column[0] for column in cursor.description]
        headers = [dict(zip(columns, row)) for row in cursor.fetchall()]
    return select_headers(headers, aptem_by_profile, start=start, end=end, moved_ids=ids, moved_keys=keys)


def bounded_booking_query(events, overlays, reconciliations):
    """All exact/legacy candidates, including conflicts and moved-out bookings."""
    from coach_api.models import CoachCalendarEvent

    keys = {event['eventKey'] for event in events} | {row.event_key for row in overlays}
    profile_ids = {int(event['learnerId']) for event in events}
    enrolment_ids = {int(event['enrolmentId']) for event in events if str(event.get('enrolmentId', '')).isdigit()}
    review_ids = sorted({int(event['reviewId']) for event in events})
    # Keep the month unrestricted: moving a booking must not sever its identity.
    legacy = r'^learner-book:(mcm|progress-review):[^:]+:[0-9]+:[^:]*:(' + '|'.join(map(str, review_ids)) + ')$'
    return CoachCalendarEvent.objects.filter(
        Q(event_key__in=keys) | Q(pk__in=[link.calendar_event_id for link in reconciliations])
        | Q(learner_profile_id__in=profile_ids | enrolment_ids, idempotency_key__regex=legacy))
