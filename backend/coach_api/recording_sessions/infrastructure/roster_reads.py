"""Coach, learner and booking reads behind the coaching recordings screens: the signed-in
staff member, a coach's learners, and the bookings in a period for one coach, many
coaches or a learner roster.
"""

from coach_api.models import CoachCalendarEvent
from coach_api.recordings.infrastructure.recordings_media import session_window
from coach_api.recordings_calendar import FAMILIES, _instant, is_lms_cancelled
from datetime import timedelta

from django.db.models import Q
from django.db.models.functions import Lower, Trim
from learner_api.models import LearnerProfile


BOOKING_FIELDS = ('event_key', 'owner_email', 'learner_profile_id', 'event_type', 'graph_event_id',
                  'meeting_link', 'scheduled_date', 'scheduled_time', 'duration_minutes',
                  'status', 'sync_state', 'updated_at')


def _email(value):
    return str(value or '').strip().casefold()


def _staff(account):
    from login.workspace_grants import staff_actor
    return staff_actor(account)


def _learners(owner=None):
    rows = LearnerProfile.objects.all()
    if owner is not None:
        rows = rows.annotate(owner_key=Lower(Trim('coach_email'))).filter(owner_key=owner)
    return list(rows.order_by('full_name', 'id').values('id', 'email', 'full_name', 'coach_email', 'learner_type'))


def _bookings(owner, start, end):
    # A one-day margin includes UK appointments overlapping either UTC boundary.
    return list(CoachCalendarEvent.objects.annotate(owner_key=Lower(Trim('owner_email')))
                .filter(Q(scheduled_date__range=(start.date() - timedelta(days=1), end.date()))
                        | (Q(scheduled_date__isnull=True, updated_at__gte=start, updated_at__lt=end)
                           & (Q(status='cancelled') | Q(sync_state='cancelled'))),
                        owner_key=owner, event_type__in=tuple(FAMILIES))
                .values(*BOOKING_FIELDS))


def _bookings_many(owners, start, end):
    result = {owner: [] for owner in owners}
    rows = CoachCalendarEvent.objects.annotate(owner_key=Lower(Trim('owner_email'))).filter(
        Q(scheduled_date__range=(start.date() - timedelta(days=1), end.date()))
        | (Q(scheduled_date__isnull=True, updated_at__gte=start, updated_at__lt=end)
           & (Q(status='cancelled') | Q(sync_state='cancelled'))),
        owner_key__in=owners, event_type__in=tuple(FAMILIES)).values(*BOOKING_FIELDS)
    for row in rows:
        result[_email(row['owner_email'])].append(row)
    return result


def _roster_bookings(owner, learner_ids, start, end, first_day, last_day):
    if not learner_ids:
        return []
    return list(CoachCalendarEvent.objects.annotate(owner_key=Lower(Trim('owner_email'))).filter(
        Q(scheduled_date__range=(start.date() - timedelta(days=1), end.date()))
        | Q(scheduled_date__isnull=True, target_date__range=(first_day, last_day))
        | (Q(scheduled_date__isnull=True, updated_at__gte=start, updated_at__lt=end)
           & (Q(status='cancelled') | Q(sync_state='cancelled'))),
        owner_key=owner, learner_profile_id__in=learner_ids,
    ).order_by('target_date', 'id').values(*BOOKING_FIELDS, 'target_date', 'sequence', 'review_completed_at'))


def _roster_booking(row, *, owner, learner_ids, start, end, first_day, last_day):
    if _email(row.get('owner_email')) != owner or str(row.get('learner_profile_id')) not in learner_ids:
        return None
    begin, finish = session_window(row)
    cancelled = is_lms_cancelled(row)
    planned_day = row.get('scheduled_date') or row.get('target_date')
    updated = _instant(row.get('updated_at'))
    if begin:
        if not (begin < end and finish > start):
            return None
        basis = 'session'
    elif not ((planned_day and first_day <= planned_day <= last_day)
              or (cancelled and updated and start <= updated < end)):
        return None
    else:
        basis = ('scheduled-date' if row.get('scheduled_date') else 'target') if planned_day and first_day <= planned_day <= last_day else 'record-updated'
    completed = _instant(row.get('review_completed_at'))
    return {
        'eventKey': row['event_key'], 'eventType': row['event_type'], 'sequence': row.get('sequence') or 1,
        'status': row.get('status') or '', 'syncState': row.get('sync_state') or '', 'cancelled': cancelled,
        'targetDate': row['target_date'].isoformat() if row.get('target_date') else None,
        'scheduledDate': row['scheduled_date'].isoformat() if row.get('scheduled_date') else None,
        'startsAt': begin.isoformat() if begin else None, 'endsAt': finish.isoformat() if finish else None,
        'reviewCompletedAt': completed.isoformat() if completed else None,
        'periodBasis': basis, 'recordUpdatedAt': updated.isoformat() if updated else None,
    }
