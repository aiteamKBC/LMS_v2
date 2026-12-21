"""Points rule and points grant payloads; no I/O.

Moved from engagement_api/views.py unchanged.
"""

def rule_to_dict(rule):
    return {
        'id': rule.id,
        'name': rule.name,
        'description': rule.description,
        'points': rule.points,
        'category': rule.category,
        'frequency': rule.frequency,
        'trigger': rule.trigger,
        'active': rule.active,
        'key': rule.key,
        'learnersImpacted': rule.learners_impacted,
        'totalPointsAwarded': rule.total_points_awarded or 0,
    }


def grant_to_dict(grant):
    return {
        'id': grant.id,
        'ruleId': grant.rule_id,
        'rule': grant.rule.name,
        'category': grant.rule.category,
        'learnerId': grant.enrolment_id,
        'learner': grant.learner_name,
        'points': grant.points,
        'awardedAt': grant.awarded_at.isoformat(),
        'awardedBy': grant.awarded_by,
        'sourceType': grant.source_type,
        'reason': grant.reason,
    }
