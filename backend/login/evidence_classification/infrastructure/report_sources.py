"""Store a saved report against the learner's evidence row and ask the evidence worker to re-audit it.

Moved from login/admin_evidence.py unchanged.
"""
import httpx
import json

from django.conf import settings
from login.evidence_classification.domain.classification_rules import (
    LEARNER_EVIDENCE,
    _updated_manifest,
)
from login.evidence_classification.infrastructure.evidence_reads import _rows


def _persist_report_source(learner_id, evidence_id, report_blob):
    rows = _rows(
        f'SELECT evidence, azure_manifest FROM {LEARNER_EVIDENCE} '
        'WHERE learner_id=%s FOR UPDATE',
        [learner_id],
    )
    if not rows:
        return
    evidence = rows[0].get('evidence')
    if isinstance(evidence, list):
        for item in evidence:
            if isinstance(item, dict) and str(item.get('id')) == str(evidence_id):
                item['report_blob'] = report_blob
                break
    manifest = _updated_manifest(rows[0].get('azure_manifest'), evidence_id, report_blob)
    _rows(
        f'''UPDATE {LEARNER_EVIDENCE}
            SET evidence=%s::jsonb, azure_manifest=%s::json
            WHERE learner_id=%s RETURNING learner_id''',
        [json.dumps(evidence or []), json.dumps(manifest) if manifest is not None else None, learner_id],
    )


def _start_evidence_reanalysis(evidence_id):
    """Ask the existing fetch-evidence worker to queue an immediate fresh audit."""
    base_url = str(getattr(settings, 'EVIDENCE_AUDIT_SERVICE_URL', '') or '').rstrip('/')
    if not base_url:
        raise RuntimeError('The evidence audit service is not configured.')
    try:
        response = httpx.post(
            f'{base_url}/api/evidence/{evidence_id}/reanalyze',
            json={}, timeout=20.0,
        )
        payload = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise RuntimeError('Could not reach the evidence audit service.') from exc
    if response.status_code >= 400 or not payload.get('queued'):
        raise RuntimeError(str(payload.get('error') or 'The evidence audit could not be queued.'))
    return payload
