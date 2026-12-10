"""Pure authored OTJH plans and reflection-hour aggregation."""
from collections import defaultdict
import re


def otjh_number(value, *, float_weight):
    if value in (None, ''):
        return None
    parsed = float_weight(value)
    if parsed:
        return parsed
    match = re.search(r'\d+(?:\.\d+)?', str(value))
    return float_weight(match.group(0)) if match else None


def apply_reflection_otjh_to_learners(learners, reflection_rows, *, float_weight):
    """Attach reflection-declared OTJH to each learner without overwriting.

    ``reflectionActualOtjh`` is the learner's own declaration, summed per
    submission; ``reflectionExpectedOtjh`` is the Component/progress expected
    figure for the same activities. Both are reported as their own fields.

    They no longer replace ``completedHours`` / ``plannedHours``: those come from
    ``"Learner"."learners"`` and cover the learner's whole programme, so
    substituting a per-reflection subtotal would under-report any learner whose
    reflections do not cover every activity. Missing canonical hours stay missing.
    """
    by_learner = defaultdict(lambda: {'actual': 0.0, 'expected': 0.0, 'seen': set()})
    for row in reflection_rows or []:
        learner_id = row.get('learnerId')
        if learner_id in (None, ''):
            continue
        submission_key = row.get('submissionId') or (
            row.get('learnerId'),
            row.get('progressEntryId'),
            row.get('activityId'),
            row.get('submittedAt'),
            row.get('dateCompleted'),
        )
        bucket = by_learner[learner_id]
        if submission_key in bucket['seen']:
            continue
        bucket['seen'].add(submission_key)
        if row.get('actualOtjh') is not None:
            bucket['actual'] += float(row.get('actualOtjh') or 0)
        if row.get('expectedOtjh') is not None:
            bucket['expected'] += float(row.get('expectedOtjh') or 0)
    for learner in learners:
        bucket = by_learner.get(learner.get('id'))
        if not bucket:
            learner['reflectionActualOtjh'] = None
            learner['reflectionExpectedOtjh'] = None
            learner['reflectionCount'] = 0
            continue
        learner['reflectionActualOtjh'] = float_weight(bucket['actual'])
        learner['reflectionExpectedOtjh'] = float_weight(bucket['expected'])
        learner['reflectionCount'] = len(bucket['seen'])
    return learners


def scope_authored_plan(module_rows, component_rows, coverage_items, *, clean_str, coverage_normalise_code, float_weight, normalise, otjh_number):
    """Authored amounts per canonical module and group ID, never display name."""
    modules = {clean_str(row.get('module_catalogue_id')): row for row in module_rows or []
               if clean_str(row.get('module_catalogue_id'))}
    group_by_module = {key: clean_str(row.get('group_id')) for key, row in modules.items()}
    otjh_by_module = {key: 0.0 for key in modules}
    ksb_by_module = {key: defaultdict(float) for key in modules}
    unknown_hours = set()
    for row in component_rows or []:
        module_id = clean_str(row.get('module_catalogue_id'))
        if module_id not in modules:
            continue
        value = otjh_number(row.get('expected_otjh'))
        if value is None:
            unknown_hours.add(module_id)
        else:
            otjh_by_module[module_id] += float(value) * row.get('_stats_count', 1)
    scope_ksb = defaultdict(float)
    for item in coverage_items or []:
        code = coverage_normalise_code(item.get('code'))
        if not code:
            continue
        scope_ksb.setdefault(code, 0.0)
        for mapping in item.get('mappings') or []:
            module_id = clean_str(mapping.get('module_id') or mapping.get('moduleId'))
            if module_id not in modules:
                continue
            value = float(mapping.get('weight') or 0) * mapping.get('_stats_count', 1)
            ksb_by_module[module_id][code] += value
            scope_ksb[code] += value
    otjh_by_group = defaultdict(float)
    ksb_by_group = defaultdict(lambda: defaultdict(float))
    for module_id, group_id in group_by_module.items():
        if not group_id:
            continue
        otjh_by_group[group_id] += otjh_by_module[module_id]
        for code, value in ksb_by_module[module_id].items():
            ksb_by_group[group_id][code] += value
    return {
        'componentCount': len(component_rows or []),
        'moduleRows': list(modules.values()),
        'moduleIds': set(modules),
        'otjhByModule': otjh_by_module,
        'ksbByModule': {key: dict(value) for key, value in ksb_by_module.items()},
        'unknownHoursModuleIds': unknown_hours,
        'groupKeys': set(otjh_by_group) | set(ksb_by_group),
        'otjhByGroup': dict(otjh_by_group),
        'ksbByGroup': {key: dict(value) for key, value in ksb_by_group.items()},
        'groupKeyById': {key: key for key in group_by_module.values() if key},
        'scopeOtjh': float_weight(sum(otjh_by_module.values())),
        'scopeKsbWeights': dict(scope_ksb),
    }


def learner_plan_group_key(plan, learner, *, clean_str, normalise):
    """An unresolved placement never borrows another group's name."""
    return clean_str(learner.get('groupId'))


def learner_authored_plan(plan, learner, unmatched='unavailable', *, float_weight, learner_plan_group_key):
    """A proven module assignment is the only source of an expectation."""
    if 'assignedModuleIds' in learner:
        module_ids = set(learner['assignedModuleIds']) & plan.get('moduleIds', set())
        basis = 'assigned_modules'
    elif learner.get('assignmentBasis') == 'module':
        module_ids = set(plan.get('moduleIds', set()))
        basis = 'module'
    else:
        group_id = learner_plan_group_key(plan, learner)
        module_ids = {row['module_catalogue_id'] for row in plan.get('moduleRows', [])
                      if group_id and str(row.get('group_id') or '').strip() == group_id
                      and str(row.get('learner_roster_mode') or '').lower() != 'manual'}
        basis = 'group'
    if not module_ids:
        return {'otjh': None, 'ksbWeights': None, 'basis': 'unavailable',
                'state': 'unavailable', 'moduleIds': [], 'hoursAvailable': False}
    weights = defaultdict(float)
    for module_id in module_ids:
        for code, value in plan.get('ksbByModule', {}).get(module_id, {}).items():
            weights[code] += value
    hours_available = not (module_ids & plan.get('unknownHoursModuleIds', set()))
    return {
        'otjh': float_weight(sum(plan.get('otjhByModule', {}).get(key, 0) for key in module_ids)) if hours_available else None,
        'ksbWeights': dict(weights), 'basis': basis, 'state': 'ready',
        'hoursAvailable': hours_available, 'moduleIds': sorted(module_ids),
    }


def learner_plans_for_scope(plan, learners, *, learner_authored_plan, learner_plan_group_key):
    return {learner.get('id'): learner_authored_plan(plan, learner) for learner in learners or []}


def scope_otjh_summary(plan, learner_plans, learners, activities, *, float_weight, learner_authored_plan, otjh_number):
    """Achieved vs planned OTJH for one scope, and the per-learner rows behind it.

    ``achievedTotal`` is the credited figure and the one to show: a learner's own
    declared hours where the reflection exists, and the component's expected
    hours where the activity completed without one. Reporting only declared hours
    would under-count every quiz and assignment that carries no reflection;
    reporting only expected hours would ignore what the learner actually wrote.
    Both underlying totals are returned so either can be read on its own.

    ``authoredTotal`` is everything this scope contains; ``plannedTotal`` is the
    sum of what its learners are each assigned. They differ whenever a scope
    spans more than one group — see ``scope_authored_plan``.
    """
    buckets = {}
    for entry in activities or []:
        if not entry.get('countsTowardAchievement'):
            continue
        if entry.get('scopeStatus') not in (None, '', 'in_scope'):
            continue
        learner_id = entry.get('learnerId')
        bucket = buckets.setdefault(learner_id, {
            'declared': 0.0, 'credited': 0.0, 'activities': 0, 'reflections': 0,
        })
        bucket['activities'] += 1
        expected = otjh_number(entry.get('expectedOtjh'))
        actual = otjh_number(entry.get('actualOtjh'))
        if actual is not None:
            bucket['declared'] += float(actual)
            bucket['reflections'] += 1
            bucket['credited'] += float(actual)
        elif expected is not None:
            bucket['credited'] += float(expected)
    learner_rows = []
    for learner in learners or []:
        learner_id = learner.get('id')
        learner_plan = learner_plans.get(learner_id) or learner_authored_plan(plan, learner)
        plan_available = learner_plan.get('state', 'ready') == 'ready' and learner_plan.get('otjh') is not None
        planned = float(learner_plan['otjh']) if plan_available else None
        bucket = buckets.get(learner_id) or {
            'declared': 0.0, 'credited': 0.0, 'activities': 0, 'reflections': 0,
        }
        learner_rows.append({
            'learnerId': learner_id,
            'learnerName': learner.get('name') or '',
            'email': learner.get('email') or '',
            'cohort': learner.get('cohort') or '',
            'group': learner.get('group') or '',
            'plannedOtjh': float_weight(planned) if planned is not None else None,
            'planState': 'ready' if plan_available else 'unavailable',
            'plannedBasis': learner_plan.get('basis') or 'scope',
            'achievedOtjh': float_weight(bucket['credited']),
            'declaredOtjh': float_weight(bucket['declared']),
            'completedActivityCount': bucket['activities'],
            'reflectionCount': bucket['reflections'],
            'progressPercentage': (
                round(min(bucket['credited'] / planned, 1) * 100, 1) if planned else (0 if planned == 0 else None)
            ),
            # The learner's whole-programme figures from "Learner"."learners",
            # kept alongside so a scope total is never mistaken for them.
            'programmeCompletedHours': learner.get('completedHours'),
            'programmeTargetHours': learner.get('targetHours'),
        })
    achieved_total = float_weight(sum(row['achievedOtjh'] for row in learner_rows))
    declared_total = float_weight(sum(row['declaredOtjh'] for row in learner_rows))
    unavailable_count = sum(row['planState'] != 'ready' for row in learner_rows)
    unassigned_count = sum((learner_plans.get(row.get('id')) or {}).get('state') != 'ready' for row in learners or [])
    planned_total = None if unavailable_count else float_weight(sum(row['plannedOtjh'] for row in learner_rows))
    return {
        'planState': 'unavailable' if unavailable_count else 'ready',
        'unassignedLearnerCount': unassigned_count,
        'missingPlanHoursLearnerCount': unavailable_count - unassigned_count,
        'componentCount': plan.get('componentCount', 0),
        'learnerCount': len(learner_rows),
        # Everything this scope authored, once. Not a per-learner figure when the
        # scope spans several groups.
        'authoredTotal': plan.get('scopeOtjh', 0),
        'plannedPerLearner': (
            float_weight(planned_total / len(learner_rows)) if learner_rows and planned_total is not None else None
        ),
        'plannedTotal': planned_total,
        'achievedTotal': achieved_total,
        'declaredTotal': declared_total,
        'creditedFromExpectedTotal': float_weight(achieved_total - declared_total),
        'achievedPerLearnerAverage': (
            float_weight(achieved_total / len(learner_rows)) if learner_rows else 0
        ),
        'progressPercentage': (
            round(min(achieved_total / planned_total, 1) * 100, 1) if planned_total else (0 if planned_total == 0 else None)
        ),
        'completedActivityCount': sum(row['completedActivityCount'] for row in learner_rows),
        'reflectionCount': sum(row['reflectionCount'] for row in learner_rows),
        'learners': learner_rows,
        'sources': {
            'plannedOtjh': 'curriculum.components.expected_otjh (of the learner\'s assigned modules)',
            'authoredOtjh': 'curriculum.components.expected_otjh (whole scope)',
            'declaredOtjh': 'Learner.learning_reflection_submissions.actual_time_hours',
            'creditedFromExpected': 'learner_progress_entries.expected_otjh|curriculum.components.expected_otjh',
            'completionGate': 'learner_api.progress_rules',
        },
    }
