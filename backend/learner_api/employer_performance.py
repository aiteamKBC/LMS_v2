"""Read-only assignments and learner card metrics for the employer overview."""
from copy import copy

from django.db import connections


def legacy_assignment_count(kind, learner_id):
    """Count the Assignments tab's historical evidence without transferring files.

    Aptem component identities do not identify current curriculum modules, so
    retain this learner-wide count separately from module submission ratios.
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
    """Reuse My Learning's points, recorded hours and planned hour targets."""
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
        if module['id'].startswith('legacy:'):
            # Legacy cards carry the learner-specific target; planModule can
            # still contain the shared module's unmultiplied authoring value.
            planned = (card or {}).get('plannedHours')
        if planned is None:
            # Imported cards deliberately omit planModule. Their exact mapped
            # curriculum target is already resolved by the overview reader.
            planned = (module.get('detail') or {}).get('total_otjh')
        result[module['id']] = {
            'ksb': ({key: metric[key] for key in ('completed', 'total')}
                    if metric.get('status') in ('ready', 'empty') else None),
            'hoursProgress': {'actual': card.get('actualHours'),
                              'planned': planned} if card else None,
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
        with connections['enrolment'].cursor() as cur:
            cur.execute('''SELECT DISTINCT activity_id
                FROM "Learner".learning_reflection_submissions
                WHERE learner_kind=%s AND learner_id=%s AND activity_type='assignment'
                  AND activity_id=ANY(%s)
                  AND (status <> 'draft' OR CASE
                    WHEN jsonb_typeof(full_submission->'assignmentAttemptHistory')='array'
                    THEN jsonb_array_length(full_submission->'assignmentAttemptHistory') > 0
                    ELSE FALSE END)''', [kind, str(source.pk), sorted(refs)])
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
    return result
