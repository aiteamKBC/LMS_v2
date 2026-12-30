"""Register engagement records for audit.

Moved from system_audit/records.py unchanged.
"""
import logging

from system_audit.registrations.domain.record_rules import ROW_TIMESTAMPS
from system_audit.writes import attach_bulk_capture, register_model

logger = logging.getLogger('system_audit.records')


def register_engagement_records():
    """Rewards, recognition, events, clubs, points and flash cards.

    The cleanest workspace in the LMS to wire up: sixteen models, not one raw
    SQL write between them, so ORM signals plus ``attach_bulk_capture`` see
    everything without a single write path being touched.

    ``FlashCardView`` is the one model deliberately left out. It is a row per
    learner per card viewed -- the highest-volume table here by far, and machine
    traffic in everything but name. Recording it would bury the awards, claims
    and interventions people actually need to trace, for the same reason
    ``activity_trail`` excludes the learner content runner from the reading half.

    Two kinds of column are left out of the allowlists rather than redacted, on
    the rule this module applies throughout: ``Reward.image`` and
    ``Recognition.avatar_img`` are stored images, and a digest of one says
    nothing a reader of a diff could use.
    """
    try:
        from engagement_api.models import (
            AttendanceIntervention,
            Club,
            ClubMeeting,
            ClubMeetingAttendance,
            ClubMembership,
            Event,
            EventAttendance,
            EventBooking,
            FlashCard,
            FlashCardDeck,
            PointsGrant,
            PointsRule,
            Recognition,
            Reward,
            VoucherClaim,
        )
    except Exception:
        logger.warning('Engagement records could not be registered for audit.', exc_info=True)
        return

    register_model(
        Reward,
        workspace='engagement', entity_type='reward', label='Reward',
        timestamps=ROW_TIMESTAMPS,
        href='/engagement/rewards', key='id',
        title='name', context=('category', 'points', 'active'), status='category',
        columns=(
            'id', 'name', 'description', 'points', 'category', 'delivery_type',
            'stock', 'total_claimed', 'popular', 'active',
        ),
    )

    register_model(
        VoucherClaim,
        workspace='engagement', entity_type='voucher_claim', label='Voucher claim',
        href='/engagement/rewards', key='id',
        # Whose claim, for what. Neither names it alone.
        title=('learner_name', 'reward_id'), title_join=' — ', title_fallback='learner_name',
        context=('points', 'reviewed_by', 'status'),
        parent='learner_id', status='status',
        columns=(
            'id', 'learner_id', 'learner_name', 'reward_id', 'points', 'status',
            'requested_at', 'reviewed_by', 'reviewed_at',
            'delivery_type', 'delivery_method',
            'delivery_detail', 'delivery_instructions',
        ),
        # Where a voucher is being sent is a home address or a personal email.
        # That it changed is auditable; where to is not.
        redact=('delivery_detail', 'delivery_instructions'),
    )

    register_model(
        Recognition,
        workspace='engagement', entity_type='recognition', label='Recognition',
        href='/engagement/recognition', key='id',
        title='title', title_fallback='learner_name',
        context=('learner_name', 'awarded_by', 'awarded_at'),
        parent='learner_id', status='type',
        columns=(
            'id', 'learner_id', 'learner_name', 'programme_code', 'programme', 'cohort',
            'type', 'title', 'description', 'awarded_by', 'awarded_at',
            'category', 'points', 'is_public',
        ),
    )

    register_model(
        Event,
        workspace='engagement', entity_type='engagement_event', label='Event',
        timestamps=ROW_TIMESTAMPS,
        href='/engagement/events', key='id',
        title='title', context=('date', 'location', 'status'), status='status',
        columns=(
            'id', 'title', 'description', 'date', 'time', 'location', 'type',
            'event_date', 'start_time', 'end_time',
            'attendees', 'status', 'organizer',
        ),
    )

    register_model(
        EventBooking,
        workspace='engagement', entity_type='event_booking', label='Event booking',
        href='/engagement/events', key='id',
        title='learner_name', title_fallback='learner_email',
        context=('event_id', 'status', 'booked_at'),
        parent='learner_id', status='status',
        columns=(
            'id', 'event_id', 'learner_id', 'learner_name', 'learner_email',
            'status', 'booked_at', 'cancelled_at',
        ),
    )

    register_model(
        EventAttendance,
        workspace='engagement', entity_type='event_attendance', label='Event attendance',
        href='/engagement/events', key='id',
        title='learner_name',
        context=('event_id', 'status', 'marked_by'),
        parent='learner_id', status='status',
        columns=(
            'id', 'event_id', 'learner_id', 'learner_name',
            'attendee_email', 'attendee_type', 'attendance_source',
            'status', 'marked_by', 'marked_at',
        ),
        redact=('attendee_email',),
    )

    register_model(
        Club,
        workspace='engagement', entity_type='club', label='Club',
        href='/engagement/clubs', key='id',
        title='name', context=('location', 'ambassador', 'members'),
        json_columns={'sample_members'},
        columns=(
            'id', 'name', 'location', 'description',
            'ambassador', 'ambassador_role', 'members', 'sample_members', 'active',
        ),
    )

    register_model(
        ClubMeeting,
        workspace='engagement', entity_type='club_meeting', label='Club meeting',
        href='/engagement/clubs', key='id',
        title='title', context=('date', 'venue', 'scheduled'),
        parent='club_id',
        columns=('id', 'club_id', 'title', 'scheduled', 'date', 'time', 'venue', 'attendees'),
    )

    register_model(
        ClubMembership,
        workspace='engagement', entity_type='club_membership', label='Club membership',
        href='/engagement/clubs', key='id',
        title='learner_name',
        context=('club_id', 'status', 'assigned_by'),
        parent='learner_id', status='status',
        columns=(
            'id', 'club_id', 'learner_id', 'learner_name',
            'status', 'assigned_by', 'assigned_at',
        ),
    )

    register_model(
        ClubMeetingAttendance,
        workspace='engagement', entity_type='club_meeting_attendance',
        label='Club meeting attendance',
        href='/engagement/clubs', key='id',
        title='learner_name',
        context=('meeting_id', 'status', 'marked_by'),
        parent='learner_id', status='status',
        columns=(
            'id', 'meeting_id', 'learner_id', 'learner_name',
            'status', 'marked_by', 'marked_at',
        ),
    )

    register_model(
        AttendanceIntervention,
        workspace='engagement', entity_type='attendance_intervention',
        label='Attendance intervention',
        href='/engagement/attendance', key='id',
        title='learner_name', title_fallback='action',
        # Whether the employer was told is the fact most often asked for after
        # the event, so it is on the line rather than buried in the diff.
        context=('intervention_date', 'employer_notified', 'resolved'),
        parent='learner_id',
        columns=(
            'id', 'learner_id', 'learner_name', 'action',
            'employer_notified', 'intervention_date',
            'created_by', 'created_at', 'resolved', 'resolved_at',
        ),
    )

    register_model(
        PointsRule,
        workspace='engagement', entity_type='points_rule', label='Points rule',
        timestamps=ROW_TIMESTAMPS,
        href='/engagement/points', key='id',
        title='name', title_fallback='key',
        context=('category', 'points', 'active'), status='category',
        columns=(
            'id', 'name', 'description', 'points', 'category',
            'frequency', 'trigger', 'active', 'key',
        ),
    )

    register_model(
        PointsGrant,
        workspace='engagement', entity_type='points_grant', label='Points award',
        href='/engagement/points', key='id',
        title='learner_name', title_fallback='reason',
        context=('points', 'awarded_by', 'awarded_at'),
        parent='learner_id', status='source_type',
        columns=(
            'id', 'rule_id', 'learner_id', 'learner_name', 'points', 'awarded_at',
            'event_reference', 'awarded_by', 'source_type', 'source_id', 'reason',
        ),
    )

    register_model(
        FlashCardDeck,
        workspace='engagement', entity_type='flash_card_deck', label='Flash card deck',
        timestamps=ROW_TIMESTAMPS,
        href='/engagement/flash-cards', key='id',
        title='title',
        context=('programme', 'module', 'status'),
        parent='programme_id', status='status',
        columns=(
            'id', 'title', 'programme_id', 'programme', 'module', 'week_id',
            'status', 'author', 'card_count', 'ai_generated',
        ),
    )

    register_model(
        FlashCard,
        workspace='engagement', entity_type='flash_card', label='Flash card',
        timestamps=ROW_TIMESTAMPS,
        href='/engagement/flash-cards', key='id',
        title='question',
        context=('category', 'difficulty'),
        parent='deck_id',
        columns=(
            'id', 'deck_id', 'question', 'answer',
            'category', 'difficulty', 'sort_order',
        ),
    )

    for model, entity in (
        (Reward, 'reward'),
        (VoucherClaim, 'voucher_claim'),
        (Recognition, 'recognition'),
        (Event, 'engagement_event'),
        (EventBooking, 'event_booking'),
        (EventAttendance, 'event_attendance'),
        (Club, 'club'),
        (ClubMeeting, 'club_meeting'),
        (ClubMembership, 'club_membership'),
        (ClubMeetingAttendance, 'club_meeting_attendance'),
        (AttendanceIntervention, 'attendance_intervention'),
        (PointsRule, 'points_rule'),
        (PointsGrant, 'points_grant'),
        (FlashCardDeck, 'flash_card_deck'),
        (FlashCard, 'flash_card'),
    ):
        attach_bulk_capture(model, entity)
