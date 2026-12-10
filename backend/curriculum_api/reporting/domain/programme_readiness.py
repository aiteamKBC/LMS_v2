"""Programme readiness from each learner's assigned plan, with explicit gaps."""
import math


def _number(value):
    try:
        number = float(value) if value not in (None, '') else None
    except (ValueError, TypeError):
        return None
    return number if number is not None and math.isfinite(number) and number >= 0 else None


def programme_readiness(programme_id, learners, plans, progress, *, has_ksb_source):
    learner_count = len(learners)
    missing_plans = sum(plans.get(row['id'], {}).get('state') != 'ready' for row in learners)
    missing_hours = sum(_number(row.get('completedHours')) is None for row in learners)
    missing_plan_hours = sum(_number(plans.get(row['id'], {}).get('otjh')) is None for row in learners)
    completed = sum(_number(row.get('completedHours')) or 0 for row in learners)
    planned = sum(_number(plans.get(row['id'], {}).get('otjh')) or 0 for row in learners)
    otjh_reason = ('unassigned_learners' if missing_plans else
                   'missing_completed_hours' if missing_hours else
                   'missing_planned_hours' if missing_plan_hours else
                   'no_learners' if not learners else 'no_planned_hours' if not planned else '')
    expected, capped = 0.0, 0.0
    expected_by_code, complete_by_code, started = {}, {}, set()
    expected_pairs, achieved_pairs = 0, 0
    for learner in learners:
        learner_id = learner['id']
        weights = progress.get(learner_id, {})
        for code, value in (plans.get(learner_id, {}).get('ksbWeights') or {}).items():
            target = _number(value) or 0
            if not target:
                continue
            earned = _number(weights.get(code)) or 0
            expected += target
            capped += min(earned, target)
            expected_by_code[code] = expected_by_code.get(code, 0) + 1
            expected_pairs += 1
            if earned > 0:
                started.add(code)
                achieved_pairs += 1
            if earned >= target:
                complete_by_code[code] = complete_by_code.get(code, 0) + 1
    ksb_reason = ('missing_ksb_source' if not has_ksb_source else
                  'unassigned_learners' if missing_plans else
                  'no_learners' if not learners else 'no_planned_ksbs' if not expected else '')
    return {
        'scope': 'programme', 'identifier': programme_id, 'assignedLearnerCount': learner_count,
        'otjhReadiness': {
            'state': 'unavailable' if otjh_reason else 'ready', 'reason': otjh_reason,
            'completedTotal': None if missing_hours else round(completed, 4),
            'plannedTotal': None if missing_plans or missing_plan_hours else round(planned, 4),
            'progressPercentage': None if otjh_reason else round(min(completed / planned, 1) * 100, 1),
            'learnerCount': learner_count, 'unassignedLearnerCount': missing_plans,
            'missingHoursLearnerCount': missing_hours,
            'missingPlanHoursLearnerCount': missing_plan_hours,
        },
        'ksbReadiness': {
            'state': 'unavailable' if ksb_reason else 'ready', 'reason': ksb_reason,
            'consumedWeight': None if missing_plans or not has_ksb_source else round(capped, 4),
            'expectedWeight': None if missing_plans or not has_ksb_source else round(expected, 4),
            'progressPercentage': None if ksb_reason else round(min(capped / expected, 1) * 100, 1),
            'learnerCount': learner_count, 'unassignedLearnerCount': missing_plans,
            'ksbCount': len(expected_by_code), 'startedKsbCount': len(started),
            'fullyAchievedKsbCount': sum(complete_by_code.get(code, 0) == count for code, count in expected_by_code.items()),
            'expectedLearnerKsbCount': expected_pairs, 'achievedLearnerKsbCount': achieved_pairs,
        },
        'sources': {
            'assignments': 'Learner.learner_training_plan_modules; canonical placement inheritance where no saved plan exists',
            'plannedOtjh': 'curriculum.components.expected_otjh of assigned modules',
            'completedOtjh': 'canonical accepted hours (learner_api.canonical_learning.otjh_summary_bulk), not the Learner.learners.completed_hours snapshot',
            'expectedKsbWeight': 'canonical component KSB mappings of assigned modules',
            'achievedKsbWeight': 'Learner.ksb_learner_progress official eligible completion weights',
        },
    }
