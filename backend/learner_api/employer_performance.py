"""Read-only assignments and learner card metrics for the employer overview."""
from copy import copy
from html import unescape
import re
import unicodedata

from django.db import connections


def session_planned_hours(module):
    sessions = module.get('sessions_number')
    return sessions * 6 if sessions is not None and sessions >= 0 else None


def _subject_key(value):
    value = unicodedata.normalize('NFKC', unescape(str(value or ''))).casefold()
    value = re.sub(r'[^\w]+', ' ', value.replace('&', ' and ')).strip()
    # Aptem names this topic with Marketing; delivery copies omit that word.
    return 'strategy and planning' if value == 'marketing strategy and planning' else value


def _assignment_subject(title):
    title = unescape(str(title or ''))
    title = re.sub(r'[\u2010-\u2015]', '-', title)
    title = re.sub(r'^\s*[^:]+:\s*', '', title)
    title = re.sub(r'\s+-\s+assignments?\s*$', '', title, flags=re.I)
    return _subject_key(title)


def _matching_subject(module, subjects):
    titles = [module['title'], (module.get('detail') or {}).get('title'),
              (module.get('_subject') or {}).get('title')]
    matches = set()
    for title in titles:
        key = _subject_key(title)
        segments = {_subject_key(part) for part in re.split(r'\s*[-\u2010-\u2015]\s*', str(title or ''))}
        for subject in subjects:
            # Whole phrases only. A short topic must name a whole title segment.
            if subject and (subject in segments or len(subject.split()) > 1 and f' {subject} ' in f' {key} '):
                matches.add(subject)
    if not matches:
        return None
    longest = max(len(subject.split()) for subject in matches)
    best = [subject for subject in matches if len(subject.split()) == longest]
    return best[0] if len(best) == 1 else None


def subject_assignments(source, kind, modules):
    """Project Aptem's planned assignment components onto assigned topic copies.

    Only components in this learner's plan supply a denominator. Visible
    classified/restored evidence supplies submission, independently of marks.
    Multiple files for a component count once; a topic can appear on each of
    the learner's assigned deliveries without becoming another submission.
    """
    from .legacy_assignments import CLASSIFIED_SQL, RESTORED_SQL
    from . import canonical_learning

    if not modules:
        return {}
    owner = canonical_learning.require_profile(source.pk)
    if (str(owner.get('learner_type') or '').strip().lower() != kind
            or owner.get('aptem_id') is None):
        return {}
    with connections['enrolment'].cursor() as cur:
        cur.execute('''SELECT DISTINCT p.component_id, p.component_name
            FROM "Last_audit".learner_assignments p
            WHERE p.aptem_id=%s AND lower(btrim(p.component_type))='assignment'
              AND p.component_id IS NOT NULL''', [owner['aptem_id']])
        subjects = {}
        for component_id, title in cur.fetchall():
            subject = _assignment_subject(title)
            if subject:
                subjects.setdefault(subject, set()).add(str(component_id))
        matches = {module['id']: _matching_subject(module, subjects) for module in modules}
        if not any(matches.values()):
            return {}
        params = [kind, str(source.pk), '', '']
        sql = f'SELECT component_id FROM ({CLASSIFIED_SQL}) classified'
        cur.execute('SELECT to_regclass(\'"Learner".legacy_assignment_visibility\')')
        if cur.fetchone()[0]:
            sql += f' UNION SELECT component_id FROM ({RESTORED_SQL}) restored'
            params *= 2
        cur.execute(f'SELECT DISTINCT component_id FROM ({sql}) visible', params)
        submitted = {str(row[0]) for row in cur.fetchall()}
    return {module_id: {'key': subject, 'submitted': len(subjects[subject] & submitted),
                        'total': len(subjects[subject])}
            for module_id, subject in matches.items() if subject}


def legacy_assignment_count(kind, learner_id):
    """Count the Assignments tab's historical evidence without transferring files.

    Retain the learner-wide file count separately from topic-level component
    ratios: one assignment can contain several evidence files.
    """
    from .legacy_assignments import CLASSIFIED_SQL, RESTORED_SQL

    params = [kind, str(learner_id), '', '']
    sql = f'SELECT evidence_id FROM ({CLASSIFIED_SQL}) classified'
    with connections['enrolment'].cursor() as cur:
        cur.execute('SELECT to_regclass(\'"Learner".legacy_assignment_visibility\')')
        if cur.fetchone()[0]:
            sql += f' UNION SELECT evidence_id FROM ({RESTORED_SQL}) restored'
            params *= 2
        cur.execute(f'SELECT count(*) FROM ({sql}) assignments', params)
        return cur.fetchone()[0]


def module_learning_metrics(source, kind, owner, modules):
    """Reuse My Learning's activity progress, points and hour targets."""
    from .my_learning import read_catalogue

    if not modules:
        return {}
    # The catalogue installs request caches; keep the outer Overview snapshot.
    cards = read_catalogue(copy(source), kind, owner, card_metrics_only=True)['modules']
    by_id = {card['id']: card for card in cards}
    by_module = {}
    for card in cards:
        module_id = card.get('moduleId') or (card['id'][8:] if card['id'].startswith('current:') else None)
        if module_id:
            by_module.setdefault(str(module_id), []).append(card)
    result = {}
    for module in modules:
        card = by_id.get(module['id'])
        if card is None and module.get('moduleId'):
            matches = by_module.get(str(module['moduleId']), [])
            card = matches[0] if len(matches) == 1 else None
        metric = (card or {}).get('ksbProgress') or {}
        planned = ((card or {}).get('planModule') or {}).get('total_otjh')
        if card is not None and 'plannedHours' in card:
            # An explicit imported target, including unknown, is authoritative.
            planned = (card or {}).get('plannedHours')
        elif planned is None:
            # Imported cards deliberately omit planModule. Their exact mapped
            # curriculum target is already resolved by the overview reader.
            planned = (module.get('detail') or {}).get('total_otjh')
        result[module['id']] = {
            'ksb': ({key: metric[key] for key in ('completed', 'total')}
                    if metric.get('status') in ('ready', 'empty') else None),
            'hoursProgress': {'actual': card.get('actualHours'),
                              'planned': planned} if card else None,
        }
        if metric.get('status') == 'unavailable' and metric.get('reason') == 'activity_points_missing':
            # Keep the full percentage unknown, but let the employer identify
            # incomplete mappings and inspect the points that are known.
            result[module['id']]['ksbMapping'] = {
                'missingActivities': metric['unmappedActivities'],
                'mappedCompleted': metric['mappedCompleted'],
                'mappedTotal': metric['mappedTotal'],
            }
        if card and all(card.get(key) is not None for key in ('activityCount', 'completedActivityCount', 'progress')):
            result[module['id']]['activityProgress'] = {
                'completed': card['completedActivityCount'], 'total': card['activityCount'], 'percent': card['progress'],
            }
    return result


def module_assignments(source, kind, modules, *, components=()):
    # The historical Overview catalogue can suppress native activities for an
    # imported module. Its assignment submissions still belong to the authored
    # components, so use those identities when they exist for this module.
    native = {}
    for component in components:
        if str(component.get('type') or '').strip().lower() == 'assignment' and component.get('componentId'):
            native.setdefault(component.get('moduleId'), []).append({
                'id': component['componentId'], 'dedupe': f"component:{component['componentId']}",
            })
    candidates = {module['id']: [activity for activity in module['_subject']['activities']
                  if 'assignment' in str(activity.get('category') or '').lower()]
                  for module in modules}
    authored = set()
    for module in modules:
        activities = native.get(module.get('moduleId')) if module.get('moduleId') else None
        if activities:
            candidates[module['id']] = activities
            authored.add(module['id'])
    refs = {str(ref) for activities in candidates.values() for activity in activities
            for ref in activity.get('nativeRefs') or [activity.get('nativeRef') or activity['id']]}
    submitted = set()
    if refs:
        from .identity import learner_profile_for_source
        profile = learner_profile_for_source(source, source.pk, heal=False)
        if profile is None:
            raise ValueError('Employer assignments require a canonical learner profile.')
        with connections['enrolment'].cursor() as cur:
            cur.execute('''SELECT DISTINCT activity_id
                FROM "Learner".learning_reflection_submissions
                WHERE learner_kind=%s AND learner_id=%s AND activity_type='assignment'
                  AND activity_id=ANY(%s)
                  AND (status <> 'draft' OR CASE
                    WHEN jsonb_typeof(full_submission->'assignmentAttemptHistory')='array'
                    THEN jsonb_array_length(full_submission->'assignmentAttemptHistory') > 0
                    ELSE FALSE END)''', [kind, profile.pk, sorted(refs)])
            submitted = {str(row[0]) for row in cur.fetchall()}
    seen = set()
    result = {}
    for module in sorted(modules, key=lambda row: (row['title'].casefold(), row['id'])):
        total = done = 0
        for activity in candidates[module['id']]:
            key = activity.get('dedupe') or (module['id'], str(activity['id']))
            if key in seen:
                continue
            seen.add(key)
            total += 1
            native_refs = activity.get('nativeRefs') or [activity.get('nativeRef') or activity['id']]
            # Imported completion is the existing canonical historical fact.
            historical = module['id'] not in authored and module['id'].startswith('legacy:') and activity.get('completed')
            done += bool(historical or any(str(ref) in submitted for ref in native_refs))
        result[module['id']] = {'submitted': done, 'total': total}
    fallback = subject_assignments(source, kind, [module for module in modules
        if not candidates[module['id']]])
    for module_id, counts in fallback.items():
        result[module_id]['subject'] = counts
    return result
