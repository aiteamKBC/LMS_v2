"""Fixed values and pure shaping of the evidence classification page: page sizes, table names, result options, sorts, JSON lists, summaries, assignment payloads, report text, blob segments and manifests; no I/O.

Moved from login/admin_evidence.py unchanged.
"""
import ast
import json
import re
from pathlib import PurePosixPath


DEFAULT_PAGE_SIZE = 25
MAX_PAGE_SIZE = 100
TEST_LEARNER_ID = 8539
EVIDENCE_CONTAINER = "fetch-aptem-evidences"
MAX_TEXT_PREVIEW_BYTES = 1024 * 1024
EVALUATIONS = 'fetching_evidence.assignment_classification_evaluations'
EVIDENCE_ITEMS = 'fetching_evidence.evidence_items'
LEARNER_EVIDENCE = 'fetching_evidence.learner_evidence'
RESULT_OPTIONS = ["Accepted", "Referred", "TraineeAccepted", "TraineeReferred"]


def _iso(value):
    return value.isoformat() if value else None


def _json_list(value, depth=0):
    # Legacy pipeline rows sometimes contain JSON/Python list text rather
    # than arrays (including an array with one serialized list inside it).
    if isinstance(value, str) and depth < 3 and len(value) <= 64000:
        candidate = value.strip()
        if candidate.startswith('[') and candidate.endswith(']'):
            for decode in (json.loads, ast.literal_eval):
                try:
                    parsed = decode(candidate)
                except (ValueError, SyntaxError, TypeError, RecursionError):
                    continue
                if isinstance(parsed, list):
                    return _json_list(parsed, depth + 1)
    if isinstance(value, list):
        return [item for entry in value for item in _json_list(entry, depth + 1)] if depth < 4 else [str(entry) for entry in value]
    if value in (None, ""):
        return []
    return [str(value)]


def _unclassified_summary(row):
    if int(row.get("assignment_slots") or 0) == 0:
        return "No assignment components were found in the learner's evidence."
    if int(row.get("accepted_assignment_files") or 0) == 0 and int(row.get("referred_assignment_files") or 0) > 0:
        return "Assignment evidence exists, but it is referred and has not been accepted."
    if int(row.get("assignment_files") or 0) == 0:
        return "Assignment components exist, but no assignment submission file is available."
    return "No eligible accepted assignment was available for classification."


SORTS = {
    "date": "v.assignment_date DESC NULLS LAST, v.id DESC",
    "score": "v.final_score DESC, v.assignment_date DESC NULLS LAST, v.id DESC",
    "component": "lower(v.component_name), v.assignment_date DESC NULLS LAST, v.id DESC",
    "selected": "((result.evidence_id IS NOT NULL AND excluded.evidence_id IS NULL) OR manual.evidence_id IS NOT NULL) DESC, coalesce(result.rank, manual.rank) ASC NULLS LAST, v.assignment_date DESC NULLS LAST, v.id DESC",
}


def _assignment_payload(row, learner_id):
    evaluation = row.get("evaluation") if isinstance(row.get("evaluation"), dict) else {}
    selected = bool(row.get("selected"))
    selection_reasons = row.get("selection_reasons")
    if not isinstance(selection_reasons, list):
        selection_reasons = _json_list(row.get("selection_reason"))

    def chosen(key, default=None):
        admin_key = f"admin_{key}"
        if admin_key in evaluation:
            return evaluation[admin_key]
        value = row.get(key)
        return evaluation.get(key, default) if value is None else value

    evidence_id = int(row["evidence_id"])
    base = f"/login_api/admin/evidence/classified-learners/{learner_id}/evidence/{evidence_id}"
    return {
        "evidenceId": evidence_id,
        "componentId": int(row["component_id"]),
        "evidenceName": row.get("evidence_name") or f"Evidence {evidence_id}",
        "componentName": row.get("component_name") or "",
        "assignmentDate": _iso(row.get("assignment_date")),
        "rank": int(row["rank"]) if selected and row.get("rank") is not None else None,
        "finalScore": float(row.get("final_score") or 0),
        "classification": row.get("classification") or "",
        "auditReadiness": row.get("audit_readiness") or "",
        "selected": selected,
        "manuallySelected": bool(row.get("manually_selected")),
        "selectionReasons": selection_reasons,
        "reasonNotSelected": 'Unselected by an administrator.' if row.get('manually_excluded') else row.get("reason_not_selected") or row.get("exclusion_reason") or "",
        "verifiedKsbCodes": _json_list(chosen("verified_ksb_codes", [])),
        "knowledgeFound": bool(chosen("knowledge_found", False)),
        "skillsFound": bool(chosen("skills_found", False)),
        "behavioursFound": bool(chosen("behaviours_found", False)),
        "keyStrengths": _json_list(chosen("key_strengths", [])),
        "weaknesses": _json_list(chosen("weaknesses", [])),
        "risks": _json_list(chosen("risks", [])),
        "workplaceEvidenceSummary": chosen("workplace_evidence_summary", "") or "",
        "feedbackQualitySummary": chosen("feedback_quality_summary", "") or "",
        "humanVerificationRequired": bool(chosen("human_verification_required", False)),
        "humanVerificationReason": chosen("human_verification_reason", "") or "",
        "hasFile": bool(row.get("has_file")),
        "hasReport": bool(row.get("has_report")),
        "filePreviewPath": f"{base}/open/?part=file" if row.get("has_file") else None,
        "reportPreviewPath": f"{base}/open/?part=report" if row.get("has_report") else None,
    }


def _safe_blob_segment(value, default='_', max_length=150):
    value = str(value or '').strip().replace('\r', ' ').replace('\n', ' ')
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', value)
    value = re.sub(r'\s+', ' ', value).strip(' .') or default
    return value[:max_length].strip(' .')


def _updated_manifest(manifest, evidence_id, report_blob):
    if not isinstance(manifest, dict):
        return manifest
    items = manifest.get('items')
    if not isinstance(items, list):
        return manifest
    filename = PurePosixPath(report_blob).name
    previous_status = None
    matched = None
    for item in items:
        if isinstance(item, dict) and str(item.get('evidence_id')) == str(evidence_id):
            matched = item
            report = item.get('report') if isinstance(item.get('report'), dict) else {}
            previous_status = report.get('status')
            item['report'] = {'blob': report_blob, 'status': 'present', 'filename': filename}
            feedback = item.get('feedback')
            if isinstance(feedback, dict):
                feedback['report_blob'] = report_blob
                feedback['report_filename'] = filename
            break
    if matched is None:
        return manifest
    counts = manifest.get('counts')
    if isinstance(counts, dict) and previous_status == 'missing':
        counts['reports_missing'] = max(0, int(counts.get('reports_missing') or 0) - 1)
        counts['reports_present'] = int(counts.get('reports_present') or 0) + 1
    missing_ids = manifest.get('missing_ids')
    submission = matched.get('submission') if isinstance(matched.get('submission'), dict) else {}
    if isinstance(missing_ids, list) and submission.get('status') not in {'missing', 'failed'}:
        manifest['missing_ids'] = [item for item in missing_ids if str(item) != str(evidence_id)]
    return manifest


def _report_text(value, field, max_length):
    if value is None:
        return ''
    if not isinstance(value, (str, int, float)):
        raise ValueError(f'{field} must be text.')
    text = str(value).strip()
    if len(text) > max_length:
        raise ValueError(f'{field} is too long.')
    return text


def _document_name(row, blob, part):
    blob_name = PurePosixPath(str(blob).replace("\\", "/")).name
    if part == "report":
        suffix = PurePosixPath(blob_name).suffix
        stem = PurePosixPath(str(row.get("evidence_name") or "Assignment")).stem[:180]
        return f"{stem} - Assessment report{suffix}"
    return str(row.get("evidence_name") or blob_name or f"Evidence {row['evidence_id']}")
