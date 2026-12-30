"""Read and save the evidence report form.

Moved from login/admin_evidence.py unchanged.
"""
import datetime
import io
import json

from django.db import DatabaseError, transaction
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST
from learner_api import evidence_storage
from login.evidence_classification.api.responses import _error
from login.evidence_classification.domain.classification_rules import (
    EVIDENCE_CONTAINER,
    EVIDENCE_ITEMS,
    RESULT_OPTIONS,
    _report_text,
    _safe_blob_segment,
)
from login.evidence_classification.infrastructure.evidence_reads import (
    _audit_alias,
    _report_form_row,
    _rows,
)
from login.evidence_classification.infrastructure.report_sources import (
    _persist_report_source,
    _start_evidence_reanalysis,
)
from login.models import ROLE_ADMIN
from login.permissions import require_role


@require_GET
@require_role(ROLE_ADMIN)
def report_form(request, learner_id, evidence_id):
    """Prefill the Aptem-style assessment-report form for one assignment."""
    try:
        row = _report_form_row(learner_id, evidence_id)
    except DatabaseError:
        return _error('Could not load the assessment report form.', 503)
    if not row:
        return _error('Assignment not found for this learner.', 404)

    options = list(RESULT_OPTIONS)
    current_result = str(row.get('evidence_status') or '').strip()
    if current_result and current_result not in options:
        options.insert(0, current_result)
    return JsonResponse({
        'learner_name': row.get('full_name') or '',
        'activity_name': row.get('activity_name') or '',
        'evidence_name': row.get('evidence_name') or '',
        'time_spent': row.get('spent_time') or 0,
        'result': current_result or 'Accepted',
        'assessor': '',
        'date': timezone.localdate().strftime('%d/%m/%Y'),
        'result_options': options,
        'has_report': bool(row.get('report_blob')),
    })


@csrf_exempt
@require_POST
@require_role(ROLE_ADMIN)
def save_report_form(request, learner_id, evidence_id):
    """Build, store and link a real Aptem-style assessment-report PDF."""
    if request.headers.get('X-Requested-With') != 'XMLHttpRequest':
        return _error('Missing X-Requested-With header.', 403)
    try:
        payload = json.loads(request.body or b'{}')
    except (ValueError, TypeError, UnicodeDecodeError):
        return _error('Invalid form data.', 400)
    if not isinstance(payload, dict):
        return _error('Request body must be a JSON object.', 400)
    reanalyze = payload.get('reanalyze')
    if type(reanalyze) is not bool:
        return _error('reanalyze must be true or false.', 400)
    try:
        row = _report_form_row(learner_id, evidence_id)
    except DatabaseError:
        return _error('Could not load this assignment.', 503)
    if not row:
        return _error('Assignment not found for this learner.', 404)

    try:
        minutes = int(payload.get('time_spent') or 0)
        if minutes < 0 or minutes > 10_000_000:
            raise ValueError('Time spent must be a positive number of minutes.')
        result = _report_text(payload.get('result'), 'Assessment result', 200)
        allowed_results = set(RESULT_OPTIONS)
        if row.get('evidence_status'):
            allowed_results.add(str(row['evidence_status']))
        if result not in allowed_results:
            raise ValueError('Choose a valid assessment result.')
        report_data = {
            'learner_name': _report_text(payload.get('learner_name') or row.get('full_name'), 'Learner name', 1000),
            'activity_name': _report_text(payload.get('activity_name'), 'Activity name', 2000),
            'evidence_name': _report_text(payload.get('evidence_name'), 'Evidence name', 2000),
            'time_spent': minutes,
            'result': result,
            'assessor': _report_text(payload.get('assessor'), 'Assessed by', 1000),
            'date': _report_text(payload.get('date'), 'Assessment date', 20),
            'criteria': _report_text(payload.get('criteria'), 'Criteria', 50_000),
            'comments': _report_text(payload.get('comments'), 'Comments', 50_000),
            'evidence_date': row.get('completed_date'),
        }
    except (TypeError, ValueError) as exc:
        return _error(str(exc), 400)
    try:
        datetime.datetime.strptime(report_data['date'], '%d/%m/%Y')
    except ValueError:
        return _error('Assessment date must use DD/MM/YYYY.', 400)

    try:
        from login.report_pdf import build_assessment_report_pdf
        pdf = build_assessment_report_pdf(report_data)
    except Exception:
        return _error('Could not build the report PDF.', 500)
    if not pdf.startswith(b'%PDF'):
        return _error('Could not build a valid report PDF.', 500)
    if not evidence_storage.azure_configured():
        return _error('The document store is not configured.', 503)

    folder = (
        f"{_safe_blob_segment(row.get('program_name'))}/"
        f"{_safe_blob_segment(row.get('full_name'))}-{row['learner_id']}"
    )
    report_blob = f'{folder}/{evidence_id}-AssessmentReport-form.pdf'
    try:
        evidence_storage.upload_blob(
            io.BytesIO(pdf), EVIDENCE_CONTAINER, report_blob,
            'application/pdf', overwrite=True,
        )
    except Exception:
        return _error('Could not store the assessment report.', 503)

    try:
        with transaction.atomic(using=_audit_alias()):
            updated = _rows(
                f'''UPDATE {EVIDENCE_ITEMS} SET report_blob=%s, updated_at=now()
                    WHERE evidence_id=%s AND learner_id=%s RETURNING evidence_id''',
                [report_blob, evidence_id, learner_id],
            )
            if not updated:
                raise DatabaseError('Evidence changed while the report was being built.')
            _persist_report_source(learner_id, evidence_id, report_blob)
    except DatabaseError:
        return _error('The PDF was built but its evidence record could not be updated.', 503)

    reanalysis = None
    if reanalyze:
        try:
            reanalysis = _start_evidence_reanalysis(evidence_id)
        except RuntimeError:
            return _error(
                'The report was saved, but the new audit could not be started. Your previous analysis was preserved.',
                503,
            )

    return JsonResponse({
        'report_blob': report_blob,
        'analysis_required': False,
        'analysis_preserved': not reanalyze,
        'reanalyze_queued': bool(reanalysis),
        'job_id': reanalysis.get('job_id') if reanalysis else None,
    })
