"""Bounded target context for one native MCM and its preceding occurrence."""
from curriculum_api.catalogue.domain.values import as_json_value
from curriculum_api.review_management.domain import target_planning as mcm_planning
from curriculum_api.review_management.domain.instance_rules import STATUS_NOT_SCHEDULED, STATUS_SCHEDULED
from curriculum_api.review_management.domain.classification import REVIEW_TYPE_CODE_MCM
from curriculum_api.review_management.infrastructure.instance_rows import find_review_instance, get_review_instance_answers
from curriculum_api.review_management.infrastructure.template_rows import get_review_template_row
from curriculum_api.review_management.infrastructure.type_rows import get_review_type_by_code


def _mcm_previous_targets(instance_row):
    """Read only the immediately preceding occurrence for this learner/coach."""
    try:
        occurrence = int(instance_row.get('occurrence_number'))
    except (TypeError, ValueError):
        return None, []
    if occurrence <= 1:
        return None, []
    previous = find_review_instance(
        instance_row.get('review_template_id'), instance_row.get('learner_id'), occurrence - 1,
    )
    if not previous or (previous.get('coach_email') or '').strip().casefold() != (instance_row.get('coach_email') or '').strip().casefold():
        return None, []
    if previous.get('status') in (STATUS_NOT_SCHEDULED, STATUS_SCHEDULED):
        return None, []
    answers = get_review_instance_answers(previous.get('id'))
    stored = answers.get(mcm_planning.TARGETS_KEY)
    if stored:
        return previous.get('id'), mcm_planning.validate_targets(
            as_json_value(stored.get('answer'), []),
        )
    snapshot = as_json_value(previous.get('definition_snapshot'), {})
    return previous.get('id'), mcm_planning.legacy_target(
        snapshot.get('sections', []), answers,
        decode=lambda value: as_json_value(value, None),
    )


def _is_native_mcm_instance(instance_row, snapshot):
    code = snapshot.get('reviewTypeCode')
    if code:
        return code == REVIEW_TYPE_CODE_MCM
    mcm_type = get_review_type_by_code(REVIEW_TYPE_CODE_MCM)
    if not mcm_type:
        return False
    template_type_id = snapshot.get('reviewTypeId')
    if not template_type_id:
        template = get_review_template_row(instance_row.get('review_template_id'), include_deleted=True)
        template_type_id = (template or {}).get('review_type_id')
    return template_type_id == mcm_type.get('id')


def _mcm_planning_payload(instance_row, answers_by_field, sections):
    saved = answers_by_field.get(mcm_planning.TARGETS_KEY)
    targets = mcm_planning.validate_targets(
        as_json_value(saved.get('answer'), []) if saved else [],
    )
    previous_id, previous_targets = _mcm_previous_targets(instance_row)
    saved_outcomes = answers_by_field.get(mcm_planning.OUTCOMES_KEY)
    raw_outcomes = as_json_value(saved_outcomes.get('answer'), {}) if saved_outcomes else {}
    statuses = {}
    if previous_id and isinstance(raw_outcomes, dict) and raw_outcomes.get('previousInstanceId') == previous_id:
        allowed = {target['id'] for target in previous_targets}
        statuses = {
            key: value for key, value in (raw_outcomes.get('statuses') or {}).items()
            if key in allowed and value in mcm_planning.OUTCOME_VALUES
        }
    return {
        'targets': targets,
        'legacyTargets': [] if targets else mcm_planning.legacy_target(
            sections, answers_by_field,
            decode=lambda value: as_json_value(value, None),
        ),
        'previousInstanceId': previous_id,
        'previousTargets': previous_targets,
        'previousOutcomes': statuses,
    }


