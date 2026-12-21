"""Attendance intervention payload; no I/O.

Moved from engagement_api/views.py unchanged.
"""

def intervention_to_dict(intervention):
    return {
        'id': intervention.id,
        'learnerId': intervention.enrolment_id,
        'learnerName': intervention.learner_name,
        'action': intervention.action,
        'employerNotified': intervention.employer_notified,
        'interventionDate': intervention.intervention_date.isoformat() if intervention.intervention_date else None,
        'createdBy': intervention.created_by,
        'createdAt': intervention.created_at.isoformat(),
        'resolved': intervention.resolved,
        'resolvedAt': intervention.resolved_at.isoformat() if intervention.resolved_at else None,
    }
