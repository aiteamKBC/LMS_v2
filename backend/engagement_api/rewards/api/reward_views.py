"""Reward catalogue and voucher-claim endpoints.

Moved from engagement_api/views.py unchanged; views re-exports every name, so urls
and patches on engagement_api.views keep working.
"""
from datetime import datetime, timezone

from django.db import connection, transaction
from django.http import JsonResponse
from engagement_api.helpers import json_body, json_error, require_fields
from engagement_api.models import Reward, VoucherClaim
from engagement_api.permissions import (
    actor_name,
    learner_read_scope,
    require_learner_identity,
    require_self_or_staff,
    staff_error,
)
from engagement_api.rewards.domain.reward_values import (
    _CLAIM_TRANSITIONS,
    claim_to_dict,
    reward_to_dict,
)
from engagement_api.services import points_summary


def rewards_collection(request):
    if request.method == 'GET':
        rewards = Reward.objects.all().order_by('-popular', 'name')
        return JsonResponse({'rewards': [reward_to_dict(r) for r in rewards]})

    if request.method != 'POST':
        return json_error('Method not allowed.', status=405)

    error = staff_error(request)
    if error:
        return error

    payload = json_body(request)
    if payload is None:
        return json_error('Invalid JSON body.')

    missing = require_fields(payload, ['name', 'points'])
    if missing:
        return json_error('Missing required fields.', fields=missing)

    reward = Reward.objects.create(
        name=payload['name'],
        description=payload.get('description', ''),
        points=payload['points'],
        category=payload.get('category', ''),
        # No physical vouchers — every reward is fulfilled to the learner's
        # own on-file email, never a client-supplied delivery type.
        delivery_type='digital',
        stock=payload.get('stock', 0),
        image=payload.get('image', ''),
        popular=bool(payload.get('popular', False)),
        active=bool(payload.get('active', True)),
    )
    return JsonResponse({'created': True, 'reward': reward_to_dict(reward)}, status=201)


def reward_detail(request, pk):
    try:
        reward = Reward.objects.get(pk=pk)
    except Reward.DoesNotExist:
        return json_error('Reward not found.', status=404)

    if request.method == 'GET':
        return JsonResponse({'reward': reward_to_dict(reward)})

    if request.method != 'PATCH':
        return json_error('Method not allowed.', status=405)

    error = staff_error(request)
    if error:
        return error

    payload = json_body(request)
    if payload is None:
        return json_error('Invalid JSON body.')

    direct_fields = ['name', 'description', 'points', 'category', 'stock', 'image', 'popular', 'active']
    for field in direct_fields:
        if field in payload:
            setattr(reward, field, payload[field])
    # deliveryType is intentionally not editable — no physical vouchers.

    reward.save()
    return JsonResponse({'reward': reward_to_dict(reward)})


def voucher_claims_collection(request):
    if request.method == 'GET':
        learner_id, error = learner_read_scope(request)
        if error:
            return error
        claims = VoucherClaim.objects.select_related('reward').all().order_by('-requested_at')
        if learner_id:
            claims = claims.filter(enrolment_id=learner_id)
        return JsonResponse({'claims': [claim_to_dict(c) for c in claims]})

    if request.method != 'POST':
        return json_error('Method not allowed.', status=405)

    learner_id, learner_name, error = require_learner_identity(request)
    if error:
        return error

    payload = json_body(request)
    if payload is None:
        return json_error('Invalid JSON body.')

    missing = require_fields(payload, ['rewardId'])
    if missing:
        return json_error('Missing required fields.', fields=missing)

    with transaction.atomic():
        # Serialise this learner's wallet across concurrent claims. Without
        # this, the affordability check below and the claim insert are a
        # read-then-write race: two simultaneous claims can both read the
        # same starting balance and both pass.
        with connection.cursor() as cursor:
            cursor.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))', [f'engagement:wallet:{learner_id}'])

        try:
            reward = Reward.objects.select_for_update().get(pk=payload['rewardId'])
        except Reward.DoesNotExist:
            return json_error('Reward not found.', status=404)

        if not reward.active:
            return json_error('This reward is not currently available.', status=400)

        # Availability = stock minus claims that still hold a unit — pending
        # and approved claims reserve stock the same as a fulfilled one, so
        # concurrent pending claims can't oversell it. Rejecting a claim
        # frees its unit automatically, since it drops out of this count.
        active_claims = VoucherClaim.objects.filter(
            reward=reward, status__in=['pending', 'approved', 'fulfilled'],
        ).count()
        if reward.stock <= active_claims:
            return json_error('This reward is out of stock.', status=400)

        # Reserve-at-claim: points_summary() already excludes non-rejected
        # claims from the balance, so creating this claim immediately commits
        # its points — no separate reservation step is needed, and rejecting
        # it later refunds automatically by the same exclusion.
        summary = points_summary(learner_id)
        if summary['balance'] < reward.points:
            return json_error('You do not have enough available points for this reward.', status=400)

        claim = VoucherClaim.objects.create(
            enrolment_id=learner_id,
            learner_name=learner_name,
            reward=reward,
            points=reward.points,
            delivery_type=reward.delivery_type,
            delivery_method='Email' if reward.delivery_type == 'digital' else 'Post',
        )
    return JsonResponse({'created': True, 'claim': claim_to_dict(claim)}, status=201)


def voucher_claim_detail(request, pk):
    try:
        claim = VoucherClaim.objects.select_related('reward').get(pk=pk)
    except VoucherClaim.DoesNotExist:
        return json_error('Voucher claim not found.', status=404)

    if request.method == 'GET':
        error = require_self_or_staff(request, claim.enrolment_id)
        if error:
            return error
        return JsonResponse({'claim': claim_to_dict(claim)})

    if request.method != 'PATCH':
        return json_error('Method not allowed.', status=405)

    error = staff_error(request)
    if error:
        return error

    payload = json_body(request)
    if payload is None:
        return json_error('Invalid JSON body.')

    status = payload.get('status')
    if status is not None:
        if status not in dict(VoucherClaim.STATUS_CHOICES):
            return json_error('Invalid status.', status=400)
        if status != claim.status:
            allowed_next = _CLAIM_TRANSITIONS.get(claim.status, set())
            if status not in allowed_next:
                return json_error(
                    f"Cannot move a claim from '{claim.status}' to '{status}'.", status=409,
                )
            claim.status = status
            if status in ('approved', 'rejected'):
                claim.reviewed_by = actor_name(request)
                claim.reviewed_at = datetime.now(timezone.utc)
            if status == 'fulfilled':
                claim.reward.total_claimed += 1
                claim.reward.save(update_fields=['total_claimed'])
        # else: repeat PATCH of the claim's current status — a no-op, so a
        # retried 'fulfilled' PATCH doesn't re-increment total_claimed.

    if 'deliveryDetail' in payload:
        claim.delivery_detail = payload['deliveryDetail']
    if 'deliveryInstructions' in payload:
        claim.delivery_instructions = payload['deliveryInstructions']

    claim.save()
    return JsonResponse({'claim': claim_to_dict(claim)})
