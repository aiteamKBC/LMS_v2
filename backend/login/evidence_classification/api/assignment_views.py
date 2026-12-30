"""Admin decisions on one assignment: selection and KSB codes.

Moved from login/admin_evidence.py unchanged.
"""
import json
import re

from django.db import DatabaseError, transaction
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from login.evidence_classification.api.responses import _error
from login.evidence_classification.domain.classification_rules import EVALUATIONS
from login.evidence_classification.infrastructure.evidence_reads import (
    _audit_alias,
    _exclusion_source,
    _learner_and_run,
    _manual_available,
    _manual_source,
    _rows,
)
from login.models import ROLE_ADMIN
from login.permissions import require_role


@csrf_exempt
@require_POST
@require_role(ROLE_ADMIN)
def select_assignment(request, learner_id, evidence_id):
    """Select/unselect assignments without rewriting pipeline output."""
    if request.headers.get('X-Requested-With') != 'XMLHttpRequest':
        return _error('Missing X-Requested-With header.', 403)
    try:
        payload = json.loads(request.body)
    except (ValueError, UnicodeDecodeError):
        return _error('Invalid JSON body.', 400)
    if not isinstance(payload, dict):
        return _error('Request body must be a JSON object.', 400)
    run_id = payload.get('runId')
    component_id = payload.get('componentId')
    selected = payload.get('selected')
    if type(run_id) is not int or type(component_id) is not int or type(selected) is not bool:
        return _error('runId, componentId and selected are required.', 400)

    try:
        if not _manual_available():
            return _error('Manual selection is not configured yet. Please contact the administrator.', 503)
        with transaction.atomic(using=_audit_alias()):
            # Serialize all selections for this run, including capacity checks.
            locked = _rows('''SELECT id FROM fetching_evidence.assignment_classification_runs
                WHERE id = %s AND learner_id = %s FOR UPDATE''', [run_id, learner_id])
            learner = _learner_and_run(learner_id)
            if not learner:
                return _error('Active learner not found.', 404)
            if not locked or learner.get('run_id') != run_id:
                return _error('Classification changed. Refresh the page and try again.', 409)
            evidence = _rows('''SELECT v.evidence_id FROM fetching_evidence.assignment_classification_evaluations v
                JOIN fetching_evidence.evidence_items e
                  ON e.evidence_id = v.evidence_id AND e.learner_id = v.learner_id
                 AND e.component_id = v.component_id
                WHERE v.run_id = %s AND v.learner_id = %s
                  AND v.component_id = %s AND v.evidence_id = %s''',
                [run_id, learner_id, component_id, evidence_id])
            if not evidence:
                return _error('Assignment not found for this learner and classification.', 404)
            exclusions = _exclusion_source()
            manual_source = _manual_source()
            all_portfolio = _rows(f'''SELECT r.component_id, r.evidence_id, r.rank, false AS manual,
                    (x.evidence_id IS NOT NULL) AS excluded
                FROM fetching_evidence.assignment_classification_results r
                LEFT JOIN ({exclusions}) x ON x.run_id = r.run_id AND x.learner_id = r.learner_id
                  AND x.evidence_id = r.evidence_id
                WHERE r.run_id = %s AND r.learner_id = %s
                UNION ALL
                SELECT m.component_id, m.evidence_id, m.rank, true AS manual, false AS excluded FROM ({manual_source}) m
                WHERE m.run_id = %s AND m.learner_id = %s
                ''', [run_id, learner_id, run_id, learner_id])
            portfolio = [row for row in all_portfolio if not row.get('excluded')]
            existing = next((row for row in portfolio if row['component_id'] == component_id), None)
            if selected:
                if existing:
                    if existing['evidence_id'] != evidence_id:
                        return _error('Another assignment for this component is already selected.', 409)
                if not existing and len(portfolio) >= 10:
                    return _error('This portfolio already has 10 selected assignments.', 409)
            _rows(f'''UPDATE {EVALUATIONS} SET manual_selected = %s
                WHERE run_id = %s AND learner_id = %s AND component_id = %s AND evidence_id = %s
                RETURNING evidence_id''', [selected, run_id, learner_id, component_id, evidence_id])
        return JsonResponse({'selected': selected})
    except DatabaseError:
        return _error('Could not save the selection. Please try again.', 503)


@csrf_exempt
@require_POST
@require_role(ROLE_ADMIN)
def update_ksb_codes(request, learner_id, evidence_id):
    """Store the administrator's verified KSB-code override."""
    if request.headers.get('X-Requested-With') != 'XMLHttpRequest':
        return _error('Missing X-Requested-With header.', 403)
    try:
        payload = json.loads(request.body)
    except (ValueError, UnicodeDecodeError):
        return _error('Invalid JSON body.', 400)
    if not isinstance(payload, dict):
        return _error('Request body must be a JSON object.', 400)

    run_id = payload.get('runId')
    component_id = payload.get('componentId')
    ksb_codes = payload.get('verifiedKsbCodes')
    if type(run_id) is not int or type(component_id) is not int:
        return _error('runId and componentId are required.', 400)
    if not isinstance(ksb_codes, list) or len(ksb_codes) > 200 or not all(isinstance(code, str) for code in ksb_codes):
        return _error('verifiedKsbCodes must be a list of up to 200 codes.', 400)
    normalized_codes = []
    for code in ksb_codes:
        normalized = code.strip().upper()
        if not re.fullmatch(r'[KSB]\d+(?:\.\d+)*', normalized):
            return _error(f'Invalid KSB code: {code}', 400)
        if normalized not in normalized_codes:
            normalized_codes.append(normalized)

    overrides = json.dumps({'admin_verified_ksb_codes': normalized_codes})
    try:
        learner = _learner_and_run(learner_id)
        if not learner:
            return _error('Active learner not found.', 404)
        if learner.get('run_id') != run_id:
            return _error('Classification changed. Refresh the page and try again.', 409)
        updated = _rows(f'''UPDATE {EVALUATIONS}
            SET evaluation = coalesce(evaluation, '{{}}'::jsonb) || %s::jsonb
            WHERE run_id = %s AND learner_id = %s AND component_id = %s AND evidence_id = %s
            RETURNING evidence_id''', [overrides, run_id, learner_id, component_id, evidence_id])
        if not updated:
            return _error('Assignment not found for this learner and classification.', 404)
    except DatabaseError:
        return _error('Could not save the KSB codes. Please try again.', 503)

    return JsonResponse({'verifiedKsbCodes': normalized_codes})
