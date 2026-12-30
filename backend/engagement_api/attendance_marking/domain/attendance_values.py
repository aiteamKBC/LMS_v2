"""Club meeting and event attendance payload; no I/O.

Moved from engagement_api/views.py unchanged.
"""

def attendance_to_dict(record):
    return {
        'learnerId': record.enrolment_id,
        'learnerName': record.learner_name,
        'status': record.status,
        'markedBy': record.marked_by,
        'markedAt': record.marked_at.isoformat() if record.marked_at else None,
    }
