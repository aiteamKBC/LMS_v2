"""Reward and voucher-claim payloads, and the claim status moves staff may make; no I/O.

Moved from engagement_api/views.py unchanged.
"""

def reward_to_dict(reward):
    return {
        'id': reward.id,
        'name': reward.name,
        'description': reward.description,
        'points': reward.points,
        'category': reward.category,
        'deliveryType': reward.delivery_type,
        'stock': reward.stock,
        'totalClaimed': reward.total_claimed,
        'image': reward.image,
        'popular': reward.popular,
        'active': reward.active,
    }


def claim_to_dict(claim):
    return {
        'id': claim.id,
        'learnerId': claim.enrolment_id,
        'learner': claim.learner_name,
        'rewardId': claim.reward_id,
        'reward': claim.reward.name,
        'points': claim.points,
        'requestedAt': claim.requested_at.isoformat(),
        'status': claim.status,
        'reviewedBy': claim.reviewed_by,
        'reviewedAt': claim.reviewed_at.isoformat() if claim.reviewed_at else None,
        'deliveryType': claim.delivery_type,
        'deliveryMethod': claim.delivery_method,
        'deliveryDetail': claim.delivery_detail,
        'deliveryInstructions': claim.delivery_instructions,
    }


# A claim only ever moves forward, and only fulfilled claims are terminal —
# rejecting is allowed from either pending or approved (staff can back out of
# an approval before it's fulfilled).
_CLAIM_TRANSITIONS = {
    'pending': {'approved', 'rejected'},
    'approved': {'fulfilled', 'rejected'},
}
