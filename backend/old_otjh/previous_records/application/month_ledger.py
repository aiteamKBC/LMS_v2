"""One month of previous-record rows: journal rows, documents, results, evidence KSBs, LMS projection and overlays."""
import re

from learner_api.journal_sources import archived_document_reads
from old_otjh.previous_records.application.provisional_overlay import _apply_provisional_rows
from old_otjh.previous_records.domain.demo_preview import _demo_lms_rows
from old_otjh.previous_records.domain.record_tables import DOCS, ROWS
from old_otjh.previous_records.domain.row_values import ksb_codes
from old_otjh.previous_records.infrastructure.document_reads import source_documents
from old_otjh.previous_records.infrastructure.lms_projection import lms_activity_rows
from old_otjh.previous_records.infrastructure.query_transport import source_query


@archived_document_reads()
def month_rows(learner, month, *, demo=False):
    import mimetypes
    from audit_api.last_audit_ledger_views import _duration_min_sql
    rows = source_query(f'''SELECT r.id, r.month, r.category, r.source_ref, r.group_id, r.activity_id, r.title,
        r.activity_date, r.activity_time, r.planned_hours, r.actual_hours, r.timestamp_label,
        r.completion_note, r.accepted, r.updated_at, g.group_name,
        {_duration_min_sql('a')} AS duration_minutes,
        a.raw #> '{{live_lms_component,ksbs}}' AS component_ksbs,
        jk.ksbs AS journal_ksbs, lk.ksbs AS learner_ksbs,
        lk.source_preference AS ksb_source_preference, mk.ksbs AS material_ksbs
        FROM {ROWS} r
        LEFT JOIN "Last_audit".groups g ON g.group_id=r.group_id
        LEFT JOIN "Last_audit".activities a ON a.activity_id=r.activity_id
        LEFT JOIN structured_manual_activities.learner_journal_row_ksbs jk
          ON jk.row_id=r.id AND jk.aptem_id=r.aptem_id
        LEFT JOIN structured_manual_activities.learner_activity_ksbs lk
          ON lk.activity_id=r.activity_id AND lk.aptem_id=r.aptem_id
        LEFT JOIN structured_manual_activities.activity_ksbs mk ON mk.activity_id=r.activity_id
        WHERE r.aptem_id=%s AND r.month=%s AND r.deleted_at IS NULL
        ORDER BY r.activity_date NULLS LAST, r.id''', [learner['aptem_id'], month])
    docs = source_query(f'''SELECT d.id, d.manual_activity_id, d.display_name,
        d.content_type, d.size_bytes, d.uploaded_at, d.blob_name FROM {DOCS} d JOIN {ROWS} r
        ON r.id=d.manual_activity_id AND r.aptem_id=d.aptem_id
        WHERE d.aptem_id=%s AND r.month=%s AND d.deleted_at IS NULL
        AND r.deleted_at IS NULL ORDER BY d.id''', [learner['aptem_id'], month])
    for doc in docs:
        blob_name = doc.pop('blob_name', '')
        if not doc.get('content_type') or doc['content_type'] == 'application/octet-stream':
            doc['content_type'] = mimetypes.guess_type(blob_name)[0] or mimetypes.guess_type(doc['display_name'])[0]
    activity_ids = list({r['activity_id'] for r in rows if r['activity_id'] is not None})
    results = source_query('''SELECT activity_id, group_id, status, video_started,
        video_completed, reading_viewed, quiz_attempted, quiz_passed, quiz_score,
        quiz_maximum_score, quiz_attempt_number, mapped_hours, updated_at
        FROM "Last_audit".activity_results
        WHERE learner_id=%s AND activity_id=ANY(%s)''',
        [learner.get('lms_id'), activity_ids]) if activity_ids and learner.get('lms_id') else []
    evidence_ids = [int(r['source_ref'][3:]) for r in rows
                    if re.fullmatch(r'ev:[0-9]+', r.get('source_ref') or '')]
    evidence = source_query('''SELECT evidence_id, component_name, ksb_codes
        FROM fetching_evidence.evidence_items
        WHERE learner_id=%s AND evidence_id=ANY(%s)''',
        [learner['aptem_id'], evidence_ids]) if evidence_ids else []
    evidence = {str(e['evidence_id']): e for e in evidence}
    for row in rows:
        item = evidence.get((row.get('source_ref') or '')[3:], {}) if (row.get('source_ref') or '').startswith('ev:') else {}
        row['component_name'] = item.get('component_name')
        # The journal's saved row mapping wins, followed by its selected
        # learner/material mapping. An explicitly cleared mapping stays empty.
        journal_ksbs = row.pop('journal_ksbs', None)
        learner_ksbs = row.pop('learner_ksbs', None)
        material_ksbs = row.pop('material_ksbs', None)
        preference = row.pop('ksb_source_preference', None)
        component_ksbs = row.pop('component_ksbs', None)
        selected_ksbs = learner_ksbs if preference == 'learner' else material_ksbs
        if journal_ksbs is not None:
            selected_ksbs = journal_ksbs
        if selected_ksbs is None:
            selected_ksbs = item.get('ksb_codes') or component_ksbs
        row['ksb_codes'] = ksb_codes(selected_ksbs)
        row['documents'] = [d for d in docs if d['manual_activity_id'] == row['id']]
        row['results'] = [r for r in results if r['activity_id'] == row['activity_id']
                          and (row['group_id'] is None or r['group_id'] == row['group_id'])]
    rows.extend(lms_activity_rows(learner, month, rows))
    rows = _apply_provisional_rows(rows, learner, month)
    if demo:
        rows = _demo_lms_rows(rows, learner, month)
    # Read the original mirrored evidence for previously unlinked assignments.
    # This is a projection, never the legacy INSERT-based attachment backfill.
    missing_docs = [r for r in rows if r['category'] == 'assignment' and not r['documents']]
    source_docs = source_documents(learner, [r['id'] for r in missing_docs])
    for row in missing_docs:
        row['documents'] = [{k: v for k, v in doc.items() if k not in {'container', 'blob_name', 'body', 'row_id'}}
                            for doc in source_docs if doc['row_id'] == row['id']]
    return rows
