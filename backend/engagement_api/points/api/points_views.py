"""My points, leaderboard, points rules and grants endpoints.

Moved from engagement_api/views.py unchanged; views re-exports every name.
"""
from django.db import connection
from django.http import JsonResponse
from engagement_api.helpers import json_body, json_error, require_fields
from engagement_api.models import PointsGrant, PointsRule
from engagement_api.permissions import (
    actor_name,
    learner_read_scope,
    require_learner_identity,
    require_staff,
    staff_error,
)
from engagement_api.points.domain.points_values import grant_to_dict, rule_to_dict
from engagement_api.points.infrastructure.rule_stats import rules_with_stats
from engagement_api.services import points_summary


def points_me(request):
    """The signed-in learner's own authoritative points balance."""
    if request.method != 'GET':
        return json_error('Method not allowed.', status=405)
    learner_id, _learner_name, error = require_learner_identity(request)
    if error:
        return error
    result = points_summary(learner_id)
    from django.conf import settings
    if getattr(settings,'KBC_SHARED_REWARDS_READY',False) is True:
        from engagement_api.learning_policy import at
        from django.db import connections
        with connections['default'].cursor() as cursor:
            current = at(cursor)
        if current:
            result['learningFormula'] = current['settings']
    return JsonResponse(result)


def leaderboard(request):
    """Real earned-points ranking (?scope=monthly|all-time, optional ?cohort=).

    Ranked purely on granted points — spend never affects rank, matching the
    "earned, not spendable balance" framing of a leaderboard. Orphan grants
    (a learner_id with no matching enrolment row — see the reconciliation
    command) are excluded via the inner join, not just filtered by shape.

    True club-membership ranking is deferred: Engagement.club_meetings only
    tracks an integer attendee counter today, with no per-learner membership
    rows to rank within.
    """
    if request.method != 'GET':
        return json_error('Method not allowed.', status=405)

    scope = request.GET.get('scope') if request.GET.get('scope') in ('monthly', 'all-time') else 'all-time'
    cohort = request.GET.get('cohort') or None

    where = ["g.learner_id ~ '^[0-9]+$'"]
    params = []
    if scope == 'monthly':
        where.append("g.awarded_at >= date_trunc('month', now())")
    if cohort:
        where.append('placement.cohort_name = %s')
        params.append(cohort)

    with connection.cursor() as cursor:
        cursor.execute(
            f'''
            SELECT g.learner_id AS enrolment_id, g.learner_name, SUM(g.points) AS points, max(placement.cohort_name) AS cohort
            FROM "Engagement"."points_grants" g
            JOIN enrolment."Created_users" cu ON cu.id = g.learner_id::bigint
            -- Created_users no longer stores the cohort name: read it as
            -- EnrolmentUser.cohort does, through the enrolment's learner profile.
            LEFT JOIN LATERAL (
                SELECT c.cohort_name
                FROM "Learner".learners l
                LEFT JOIN curriculum.cohorts c ON c.cohort_id = l.cohort_id
                WHERE l.enrolment_id = cu.id
                ORDER BY l.id
                LIMIT 1
            ) placement ON TRUE
            WHERE {' AND '.join(where)}
            GROUP BY g.learner_id, g.learner_name
            ORDER BY points DESC, g.learner_name ASC
            LIMIT 50
            ''',
            params,
        )
        rows = cursor.fetchall()

    entries = [
        {
            'rank': index + 1, 'learnerId': learner_id, 'learner': learner_name,
            'points': int(points or 0), 'cohort': entry_cohort,
        }
        for index, (learner_id, learner_name, points, entry_cohort) in enumerate(rows)
    ]
    return JsonResponse({'scope': scope, 'cohort': cohort, 'entries': entries})


def points_rules_collection(request):
    if request.method == 'GET':
        rules = rules_with_stats().order_by('-created_at')
        return JsonResponse({'rules': [rule_to_dict(r) for r in rules]})

    if request.method != 'POST':
        return json_error('Method not allowed.', status=405)

    error = staff_error(request)
    if error:
        return error

    payload = json_body(request)
    if payload is None:
        return json_error('Invalid JSON body.')

    missing = require_fields(payload, ['name', 'points', 'category', 'frequency', 'trigger'])
    if missing:
        return json_error('Missing required fields.', fields=missing)

    rule = PointsRule.objects.create(
        name=payload['name'],
        description=payload.get('description', ''),
        points=payload['points'],
        category=payload['category'],
        frequency=payload['frequency'],
        trigger=payload['trigger'],
        active=bool(payload.get('active', True)),
        key=payload.get('key'),
    )
    rule = rules_with_stats().get(pk=rule.pk)
    return JsonResponse({'created': True, 'rule': rule_to_dict(rule)}, status=201)


def points_rule_detail(request, pk):
    try:
        rule = rules_with_stats().get(pk=pk)
    except PointsRule.DoesNotExist:
        return json_error('Points rule not found.', status=404)

    if request.method == 'GET':
        return JsonResponse({'rule': rule_to_dict(rule)})

    if request.method != 'PATCH':
        return json_error('Method not allowed.', status=405)

    error = staff_error(request)
    if error:
        return error

    payload = json_body(request)
    if payload is None:
        return json_error('Invalid JSON body.')

    # 'key' is deliberately excluded — automated award paths (the progress
    # hook, flash-card flips, recognition grants) call services.grant_points()
    # by key, so it must stay stable once set. Retire the rule (active=False)
    # and create a new one instead of repointing an existing key.
    if rule.key in {'accepted_learning_hour_v2','first_submitted_quiz_v2','verified_learning_bonus_v2'}:
        return json_error('Use the Learning points policy controls for calculated learning rewards.', status=409)
    direct_fields = ['name', 'description', 'points', 'category', 'frequency', 'trigger', 'active']
    for field in direct_fields:
        if field in payload:
            setattr(rule, field, payload[field])

    rule.save()
    rule = rules_with_stats().get(pk=rule.pk)
    return JsonResponse({'rule': rule_to_dict(rule)})


@require_staff
def points_rule_grants(request, rule_id):
    try:
        rule = PointsRule.objects.get(pk=rule_id)
    except PointsRule.DoesNotExist:
        return json_error('Points rule not found.', status=404)

    if request.method == 'GET':
        # select_related avoids a redundant re-fetch of `rule` per grant —
        # grant_to_dict reads grant.rule.name/category, and Django's reverse
        # FK manager doesn't back-populate the parent instance automatically.
        grants = rule.grants.select_related('rule').order_by('-awarded_at')
        return JsonResponse({'grants': [grant_to_dict(g) for g in grants]})

    if request.method != 'POST':
        return json_error('Method not allowed.', status=405)

    payload = json_body(request)
    if payload is None:
        return json_error('Invalid JSON body.')

    missing = require_fields(payload, ['learnerId', 'learnerName'])
    if missing:
        return json_error('Missing required fields.', fields=missing)

    try:
        points = int(payload.get('points', rule.points))
    except (TypeError, ValueError):
        return json_error('points must be an integer.', status=400)
    points = max(0, points)

    grant = PointsGrant.objects.create(
        rule=rule,
        enrolment_id=str(payload['learnerId']),
        learner_name=payload['learnerName'],
        points=points,
        awarded_by=actor_name(request),
        source_type='manual',
        reason=(payload.get('reason') or None),
    )
    return JsonResponse({'created': True, 'grant': grant_to_dict(grant)}, status=201)


def points_grants_collection(request):
    if request.method != 'GET':
        return json_error('Method not allowed.', status=405)

    learner_id, error = learner_read_scope(request)
    if error:
        return error

    grants = PointsGrant.objects.select_related('rule').order_by('-awarded_at')
    if learner_id:
        grants = grants.filter(enrolment_id=learner_id)
    return JsonResponse({'grants': [grant_to_dict(grant) for grant in grants]})
