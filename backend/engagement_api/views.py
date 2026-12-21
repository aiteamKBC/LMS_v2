"""Engagement endpoints: a facade over engagement_api/<context>/{domain,application,infrastructure,api}/.

The code lives in rewards, points, recognition, events, clubs, attendance_marking,
interventions, analytics, reports and flashcards. Every moved name is re-exported
here, so urls.py and ``mock.patch('engagement_api.views.<name>')`` keep working
(see views_compat.py).
"""
from django.core.cache import cache  # noqa: F401 - tests patch views.cache
from django.db import connection  # noqa: F401 - tests patch views.connection

from .models import AttendanceIntervention, ClubMembership, PointsGrant  # noqa: F401 - tests patch views.<model>
from .permissions import staff_error  # noqa: F401 - tests patch views.staff_error
from .services import compute_engagement_score  # noqa: F401 - tests patch views.compute_engagement_score
from engagement_api.rewards.domain.reward_values import (  # noqa: F401 - views stays the patch point
    _CLAIM_TRANSITIONS,
    claim_to_dict,
    reward_to_dict,
)
from engagement_api.rewards.api.reward_views import (  # noqa: F401 - views stays the patch point
    reward_detail,
    rewards_collection,
    voucher_claim_detail,
    voucher_claims_collection,
)
from engagement_api.points.domain.points_values import (  # noqa: F401 - views stays the patch point
    grant_to_dict,
    rule_to_dict,
)
from engagement_api.points.infrastructure.rule_stats import (  # noqa: F401 - views stays the patch point
    rules_with_stats,
)
from engagement_api.points.api.points_views import (  # noqa: F401 - views stays the patch point
    leaderboard,
    points_grants_collection,
    points_me,
    points_rule_detail,
    points_rule_grants,
    points_rules_collection,
)
from engagement_api.recognition.domain.recognition_values import (  # noqa: F401 - views stays the patch point
    recognition_to_dict,
)
from engagement_api.recognition.api.recognition_views import (  # noqa: F401 - views stays the patch point
    recognition_detail,
    recognitions_collection,
)
from engagement_api.attendance_marking.domain.attendance_values import (  # noqa: F401 - views stays the patch point
    attendance_to_dict,
)
from engagement_api.attendance_marking.infrastructure.attendance_records import (  # noqa: F401 - views stays the patch point
    _mark_attendance_records,
)
from engagement_api.events.domain.event_values import (  # noqa: F401 - views stays the patch point
    event_booking_to_dict,
    event_to_dict,
)
from engagement_api.events.api.event_views import (  # noqa: F401 - views stays the patch point
    event_attendance_collection,
    event_booking_detail,
    event_bookings_collection,
    event_detail,
    events_collection,
)
from engagement_api.clubs.domain.club_values import (  # noqa: F401 - views stays the patch point
    club_to_dict,
    meeting_to_dict,
    member_to_dict,
)
from engagement_api.clubs.api.club_views import (  # noqa: F401 - views stays the patch point
    club_detail,
    club_meeting_attendance_collection,
    club_meeting_detail,
    club_meetings_collection,
    club_member_detail,
    club_members_collection,
    clubs_collection,
)
from engagement_api.interventions.domain.intervention_values import (  # noqa: F401 - views stays the patch point
    intervention_to_dict,
)
from engagement_api.interventions.api.intervention_views import (  # noqa: F401 - views stays the patch point
    attendance_intervention_detail,
    attendance_interventions_collection,
)
from engagement_api.analytics.domain.learner_signals import (  # noqa: F401 - views stays the patch point
    _last_active,
    _quiz_average,
    _risk_level,
)
from engagement_api.analytics.application.learner_analytics import (  # noqa: F401 - views stays the patch point
    build_learner_analytics,
    learner_analytics_batch_size,
)
from engagement_api.analytics.api.analytics_views import (  # noqa: F401 - views stays the patch point
    learner_analytics,
    stats_overview,
)
from engagement_api.reports.infrastructure.report_builders import (  # noqa: F401 - views stays the patch point
    REPORT_BUILDERS,
    _club_activity_report,
    _event_attendance_report,
    _points_rewards_report,
)
from engagement_api.reports.api.report_views import (  # noqa: F401 - views stays the patch point
    report_data,
)
from engagement_api.flashcards.domain.flashcard_values import (  # noqa: F401 - views stays the patch point
    DECK_STATUSES,
    FLASH_CARD_RULE_KEY,
    _build_week_id,
    _is_placeholder_training_value,
    _week_number_from_value,
    card_to_dict,
    deck_to_dict,
)
from engagement_api.flashcards.infrastructure.flip_points import (  # noqa: F401 - views stays the patch point
    flash_card_points,
)
from engagement_api.flashcards.api.deck_views import (  # noqa: F401 - views stays the patch point
    flash_card_deck_cards,
    flash_card_deck_detail,
    flash_card_decks,
    flash_card_flip,
    generate_flashcards_view,
    training_plan_options,
)


# Dashboard analytics doesn't need per-request freshness — see learner_analytics.
# (learner-analytics itself now uses analytics_cache: 15 minutes, one build at a time.)
CACHE_TTL_SECONDS = 45


from .views_compat import forward_attribute_writes  # noqa: E402 - must run after every definition

forward_attribute_writes(__name__, contexts=(
    "analytics", "attendance_marking", "clubs", "events", "flashcards",
    "interventions", "points", "recognition", "reports", "rewards",
))
