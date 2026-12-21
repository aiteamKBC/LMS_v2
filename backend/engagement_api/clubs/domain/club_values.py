"""Club, club meeting and club member payloads; no I/O.

Moved from engagement_api/views.py unchanged.
"""

def meeting_to_dict(meeting):
    return {
        'id': meeting.id,
        'title': meeting.title,
        'scheduled': meeting.scheduled,
        'date': meeting.date,
        'time': meeting.time,
        'venue': meeting.venue,
        'attendees': meeting.attendees,
    }


def member_to_dict(member):
    return {
        'id': member.id,
        'learnerId': member.enrolment_id,
        'learnerName': member.learner_name,
        'assignedBy': member.assigned_by,
        'assignedAt': member.assigned_at.isoformat(),
    }


def club_to_dict(club):
    # members/sampleMembers are derived from live ClubMembership rows, not
    # the stored counter/JSON list — same "never trust a drifting counter"
    # fix already applied to voucher claims (total_claimed) and stats_overview.
    active_members = [m for m in club.memberships.all() if m.status == 'active']
    return {
        'id': club.id,
        'name': club.name,
        'location': club.location,
        'description': club.description,
        'ambassador': club.ambassador,
        'ambassadorRole': club.ambassador_role,
        'members': len(active_members),
        'sampleMembers': [
            ''.join(part[0] for part in m.learner_name.split()[:2]).upper()
            for m in active_members[:5]
        ],
        'active': club.active,
        'meetings': [meeting_to_dict(m) for m in club.meetings.all()],
    }
