"""Recognition payload; no I/O.

Moved from engagement_api/views.py unchanged.
"""

def recognition_to_dict(recognition):
    return {
        'id': recognition.id,
        'learnerId': recognition.enrolment_id,
        'learner': recognition.learner_name,
        'avatarImg': recognition.avatar_img,
        'programmeCode': recognition.programme_code,
        'programme': recognition.programme,
        'cohort': recognition.cohort,
        'type': recognition.type,
        'title': recognition.title,
        'description': recognition.description,
        'awardedBy': recognition.awarded_by,
        'awardedAt': recognition.awarded_at.isoformat(),
        'category': recognition.category,
        'points': recognition.points,
        'public': recognition.is_public,
    }
