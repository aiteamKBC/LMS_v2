"""Explicit learner-owned historical review; no grading, progress or hours writes."""
import json

from django.db import connections

PREFIX = 'history:'


def is_historical(component_id):
    return str(component_id).startswith(PREFIX)


# Summary reads never hydrate frozen question/answer snapshots. Existing archived
# attempts are reached by an explicit component reference, never a title alias.
BASE = '''
 FROM "Learner".learner_free_course_historical_activities l
 JOIN "Learner".learner_free_courses e ON e.id=l.assignment_id
 JOIN curriculum.free_courses c ON c.id=e.free_course_ref AND c.status='active'
 JOIN curriculum.historical_components h ON h.id=l.historical_component_ref
 WHERE e.learner_id=%s AND e.free_course_ref=ANY(%s)
 AND h.historical_only AND h.deleted_at IS NULL
'''
MATCH = '''a.learner_id=e.learner_id AND a.kind='quiz' AND
 (a.historical_component_ref=h.id OR
  (l.existing_free_component_ref IS NOT NULL AND a.free_component_ref=l.existing_free_component_ref))'''


def activities(learner_id, course_ids):
    if not course_ids:
        return []
    with connections['enrolment'].cursor() as cursor:
        cursor.execute('''SELECT e.free_course_ref,h.id,h.title,h.source_section_ref,
          h.source_section_title,l.source_position,l.display_ordinal,l.existing_free_component_ref,
          EXISTS(SELECT 1 FROM "Learner".subject_activity_attempts a WHERE ''' + MATCH + '''
            AND a.completed IS TRUE AND a.passed IS TRUE AND a.submitted_at IS NOT NULL) completed
          ''' + BASE + ' ORDER BY e.free_course_ref,l.display_ordinal,h.id',
          [learner_id, list(course_ids)])
        names = [c[0] for c in cursor.description]
        return [dict(zip(names, row)) for row in cursor.fetchall()]


def activity(row):
    completed = bool(row['completed'])
    return {'componentId': PREFIX + row['id'], 'title': row['title'], 'type': 'quiz',
            'historyOnly': True, 'quizId': None, 'expectedOtjh': None,
            'completed': completed, 'is_completed': completed,
            'activity_state': 'completed' if completed else 'not_started',
            'sourceSection': row['source_section_title'], 'sourcePosition': row['source_position']}


def merge_detail(detail, rows):
    rows = [r for r in rows if r['free_course_ref'] == detail['freeCourseId']]
    if not rows:
        return detail
    reused = {r['existing_free_component_ref'] for r in rows if r['existing_free_component_ref']}
    for week in detail['weeks']:
        week['activities'] = [a for a in week['activities'] if a['componentId'] not in reused]
    ordered = [a['componentId'] for w in detail['weeks'] for a in w['activities']]
    historical = []
    for row in sorted(rows, key=lambda r: (r['display_ordinal'], r['id'])):
        item = activity(row)
        historical.append(item)
        ordered.insert(min(row['display_ordinal'] - 1, len(ordered)), item['componentId'])
    # A display section, not a fabricated native curriculum week or reactivation.
    detail['weeks'].append({'weekId': PREFIX + detail['freeCourseId'], 'weekNumber': 0,
        'weekTitle': 'Historical activities', 'displayOrder': len(detail['weeks']),
        'activities': historical})
    detail['activityOrder'] = ordered
    return detail


def review(learner_id, component_id, course_ids):
    if not is_historical(component_id) or not course_ids:
        return None
    with connections['enrolment'].cursor() as cursor:
        cursor.execute('''SELECT h.id,h.title,h.source_payload->'free_course_review',
          l.existing_free_component_ref ''' + BASE + ' AND h.id=%s',
          [learner_id, list(course_ids), component_id[len(PREFIX):]])
        row = cursor.fetchone()
        if row is None:
            return None
        historical_id, title, snapshot, reused = row
        cursor.execute('''SELECT id,score_percent,passed,completed,started_at,submitted_at
          FROM "Learner".subject_activity_attempts
          WHERE learner_id=%s AND kind='quiz' AND submitted_at IS NOT NULL
          AND (historical_component_ref=%s OR (%s IS NOT NULL AND free_component_ref=%s))
          ORDER BY submitted_at DESC,id DESC LIMIT 50''',
          [learner_id, historical_id, reused, reused])
        attempts = [dict(attemptId=str(a[0]), grade=float(a[1]) if a[1] is not None else None, passed=a[2], completed=a[3],
                         startedAt=a[4], submittedAt=a[5]) for a in cursor.fetchall()]
    # Whitelist only frozen question/option text. Neither keys nor other learners'
    # answers/scores/provenance may escape the private recovery snapshot.
    snapshot = json.loads(snapshot) if isinstance(snapshot, str) else (snapshot or {})
    questions = [{'id': str(q['id']), 'text': q['text'],
                  'options': [{'text': o['text']} for o in q.get('options', [])]}
                 for q in snapshot.get('questions', [])]
    return {'id': historical_id, 'title': title, 'historyOnly': True,
            'historicalReview': True, 'passingGrade': snapshot.get('passingGrade'),
            'questions': [], 'reviewQuestions': questions, 'attempts': attempts}
