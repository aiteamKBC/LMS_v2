"""Points/rewards, club activity and event attendance report rows.

Moved from engagement_api/views.py unchanged.
"""
from django.db.models import Count, Sum
from django.utils import timezone as dj_timezone
from engagement_api.models import (
    Club,
    Event,
    EventAttendance,
    EventBooking,
    PointsGrant,
    Reward,
    VoucherClaim,
)


def _points_rewards_report():
    real_learner = {'enrolment_id__regex': r'^\d+$'}
    month_start = dj_timezone.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)

    total_awarded = PointsGrant.objects.filter(**real_learner).aggregate(total=Sum('points'))['total'] or 0
    awarded_this_month = (
        PointsGrant.objects.filter(**real_learner, awarded_at__gte=month_start).aggregate(total=Sum('points'))['total'] or 0
    )
    by_category = [
        {
            'category': row['rule__category'] or 'Uncategorised',
            'points': row['points'] or 0,
            'learners': row['learners'],
        }
        for row in (
            PointsGrant.objects.filter(**real_learner)
            .values('rule__category')
            .annotate(points=Sum('points'), learners=Count('enrolment_id', distinct=True))
            .order_by('-points')
        )
    ]
    claims_by_status = dict(
        VoucherClaim.objects.values('status').annotate(total=Count('id')).values_list('status', 'total')
    )
    points_committed = VoucherClaim.objects.exclude(status='rejected').aggregate(total=Sum('points'))['total'] or 0
    top_rewards = [
        {'name': row['name'], 'claims': row['total_claimed'], 'points': row['points']}
        for row in Reward.objects.order_by('-total_claimed')[:5].values('name', 'total_claimed', 'points')
    ]

    return {
        'totalPointsAwarded': total_awarded,
        'pointsAwardedThisMonth': awarded_this_month,
        'pointsCommittedToClaims': points_committed,
        'byCategory': by_category,
        'claimsByStatus': {status: claims_by_status.get(status, 0) for status in ('pending', 'approved', 'rejected', 'fulfilled')},
        'topRewards': top_rewards,
    }


def _club_activity_report():
    clubs = Club.objects.prefetch_related('memberships', 'meetings').all().order_by('name')
    rows = []
    for club in clubs:
        active_members = [m for m in club.memberships.all() if m.status == 'active']
        meetings = list(club.meetings.all())
        rows.append({
            'clubId': club.id,
            'name': club.name,
            'location': club.location,
            'members': len(active_members),
            'meetings': len(meetings),
            'meetingsScheduled': sum(1 for m in meetings if m.scheduled),
            'totalAttendanceMarked': sum(m.attendees for m in meetings),
        })
    points_awarded = (
        PointsGrant.objects.filter(rule__key='club_meeting_attended').aggregate(total=Sum('points'))['total'] or 0
    )
    return {
        'clubs': rows,
        'totalClubs': len(rows),
        'totalMembers': sum(row['members'] for row in rows),
        'totalMeetings': sum(row['meetings'] for row in rows),
        'pointsAwardedForAttendance': points_awarded,
    }


def _event_attendance_report():
    events = Event.objects.all().order_by('-created_at')
    rows = []
    for event in events:
        booked = EventBooking.objects.filter(event=event, status='booked').count()
        present = EventAttendance.objects.filter(event=event, status='present').count()
        absent = EventAttendance.objects.filter(event=event, status='absent').count()
        rows.append({
            'eventId': event.id,
            'title': event.title,
            'date': event.date,
            'type': event.type,
            'booked': booked,
            'present': present,
            'absent': absent,
            'attendanceRate': round(present / booked * 100) if booked else None,
        })
    points_awarded = (
        PointsGrant.objects.filter(rule__key='event_attended').aggregate(total=Sum('points'))['total'] or 0
    )
    return {
        'events': rows,
        'totalEvents': len(rows),
        'totalBooked': sum(row['booked'] for row in rows),
        'totalPresent': sum(row['present'] for row in rows),
        'pointsAwardedForAttendance': points_awarded,
    }


REPORT_BUILDERS = {
    'points-rewards': _points_rewards_report,
    'club-activity': _club_activity_report,
    'event-attendance': _event_attendance_report,
}
