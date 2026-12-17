"""Course display completion; accepted time does not turn a failed quiz into a pass."""


def course_completion(record, definition, completed):
    if not completed or record.get('hours_only'):
        return False
    course = str(definition['source_course_ref'])
    reference = definition['source_activity_id']
    if not reference.startswith('quiz:'):
        return completed
    if [course, reference] in record.get('_completed_quiz_routes', []):
        return True
    statuses = set()
    for source in record.get('sources') or []:
        if source.get('source_system') != 'old_lms' or str(source.get('source_course_ref')) != course:
            continue
        source_ref = str(source.get('source_activity_id') or '')
        if source_ref in (reference, f'course:{course}:{reference}'):
            statuses.add(str(source.get('activity_status') or '').strip().lower())
    graded = str(record.get('kind') or '').strip().lower() == 'quiz'
    if graded:
        statuses.add(str(record.get('activity_status') or '').strip().lower())
    if 'passed' in statuses or (graded and record.get('passed') is True):
        return True
    if 'failed' in statuses or (graded and record.get('passed') is False):
        return False
    return completed
