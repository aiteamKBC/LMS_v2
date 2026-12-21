"""Public effectiveness projection of one rated quality review (no learner data)."""
import json

from coach_api.quality.infrastructure import quality_review_store as store


def effectiveness_summary(row):
    def decoded(value, expected):
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError as error:
                raise store.ReviewUnavailable() from error
        if not isinstance(value, expected):
            raise store.ReviewUnavailable()
        return value

    sections = decoded(row.get('sections') if row.get('sections') is not None else [], list)
    labels = {field.get('id'): field.get('text') for section in sections if isinstance(section, dict)
              for field in section.get('criteria', []) if isinstance(field, dict) and field.get('type', 'rating') == 'rating'}
    ratings = decoded(row.get('criteria') if row.get('criteria') is not None else {}, dict)
    criteria = [{'id':key, 'label':labels.get(key) or key, 'rating':value['rating']}
                for key,value in ratings.items() if isinstance(value,dict)
                and value.get('rating') in ('gold','green','amber','red')]
    return {'id':str(row['id']), 'coachEmail':row['coach_email'], 'coachName':row.get('coach_name') or row['coach_email'],
            'startsAt':row['starts_at'].isoformat(),
            'meetingKey':row.get('meeting_id') or ':'.join((row.get('event_id') or str(row['id']),row['starts_at'].isoformat())),
            'formKey':row.get('review_type') or row.get('definition_id') or str(row['id']),
            'formTitle':row.get('form_title') or row.get('review_type') or 'Quality form',
            'criteria':criteria}
