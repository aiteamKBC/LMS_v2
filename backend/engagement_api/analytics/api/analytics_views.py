"""Engagement stats and learner analytics endpoints.

Moved from engagement_api/views.py unchanged; views re-exports every name.
"""
from django.db.models import Sum
from django.http import JsonResponse
from django.utils import timezone as dj_timezone
from engagement_api.analytics.application.learner_analytics import build_learner_analytics
from engagement_api.analytics_cache import AnalyticsPreparing, cached_build
from engagement_api.helpers import json_error
from engagement_api.models import EventBooking, PointsGrant, VoucherClaim
from engagement_api.permissions import staff_error


def stats_overview(request):
    """Staff-only aggregate counts for the engagement command-centre overview.

    Every number here comes from a live COUNT/SUM over the real tables —
    voucher stock/claim counts intentionally don't use Reward.total_claimed
    (see the reserve-at-claim note on voucher_claims_collection: that counter
    drifts on replay, so live claim rows are the source of truth here too).
    """
    if request.method != 'GET':
        return json_error('Method not allowed.', status=405)
    error = staff_error(request)
    if error:
        return error

    month_start = dj_timezone.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    real_learner = {'enrolment_id__regex': r'^\d+$'}

    points_awarded = PointsGrant.objects.filter(**real_learner).aggregate(total=Sum('points'))['total'] or 0
    points_awarded_this_month = (
        PointsGrant.objects.filter(**real_learner, awarded_at__gte=month_start).aggregate(total=Sum('points'))['total'] or 0
    )
    claimed_statuses = ('approved', 'fulfilled')
    vouchers_claimed = VoucherClaim.objects.filter(status__in=claimed_statuses).count()
    vouchers_claimed_this_month = VoucherClaim.objects.filter(status__in=claimed_statuses, requested_at__gte=month_start).count()
    active_learners = (
        PointsGrant.objects.filter(**real_learner, awarded_at__gte=month_start).values('enrolment_id').distinct().count()
    )
    event_seats_booked = EventBooking.objects.filter(status='booked').count()

    return JsonResponse({
        'pointsAwarded': points_awarded,
        'pointsAwardedThisMonth': points_awarded_this_month,
        'vouchersClaimed': vouchers_claimed,
        'vouchersClaimedThisMonth': vouchers_claimed_this_month,
        'activeLearners': active_learners,
        'eventSeatsBooked': event_seats_booked,
    })


def learner_analytics(request):
    """Bulk, real per-learner analytics for the engagement roster surfaces
    (attendance-risk, learner-engagement, the command-centre charts).

    Every field is computed from real data owned by this same backend — see
    the plan this endpoint was built against: these fields were previously
    mislabeled as permanently-mock "another team's data". One roster fetch,
    a handful of bulk sidecar queries (attendance, points, club activity,
    interventions, message response) — never a per-learner query loop.

    Still genuinely expensive at real roster scale (nested per-learner JSON
    progress, KSB/quiz derivation, a chat-identity bridge that reads the
    whole ChatLearner table) — measured at several seconds per call. Django's
    ConditionalGetMiddleware answering a repeat request with 304 does NOT
    save that cost: the view still runs to completion to compute the ETag
    before the 304 swap happens. So this is cached server-side —
    dashboard analytics doesn't need per-request freshness, and every page
    that mounts this (attendance-risk, learner-engagement, the command-centre
    charts) shares one cached result instead of each re-running the full
    computation.

    C8 (Dec 2026): the build took over 60 s and several GB, CloudFront retried
    it, two workers built it at once and one was killed for memory. Now
    (analytics_cache.cached_build) the result is cached for 15 minutes, only
    one worker builds it at a time while the others get the last good result
    (or wait), and build_learner_analytics loads learners in batches.
    """
    if request.method != 'GET':
        return json_error('Method not allowed.', status=405)
    error = staff_error(request)
    if error:
        return error

    programme = request.GET.get('programme') or None
    cohort = request.GET.get('cohort') or None

    # Same key as before: the result depends only on the filters, and every
    # staff member may see the whole roster (staff_error above).
    cache_key = f'engagement:learner-analytics:{programme or ""}:{cohort or ""}'
    try:
        learners = cached_build(cache_key, lambda: build_learner_analytics(programme, cohort))
    except AnalyticsPreparing:
        response = json_error('Learner analytics are being prepared. Try again in a moment.', status=503, code='preparing')
        response['Retry-After'] = '15'
        return response
    return JsonResponse({'learners': learners})
