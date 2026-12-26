"""Journal rows and documents: mirrored assignment evidence, one activity row and one stored document."""
import re

from learner_api.journal_sources import archived_document_reads
from old_otjh.previous_records.domain.record_tables import DOCS, ROWS
from old_otjh.previous_records.infrastructure.query_transport import source_query


@archived_document_reads()
def source_documents(learner, row_ids):
    import mimetypes
    if not row_ids:
        return []
    evidence = source_query(f'''SELECT r.id AS row_id, r.month, e.evidence_id, e.evidence_name,
        e.file_blob, e.report_blob, e.note_content, e.updated_at AS source_updated_at FROM {ROWS} r
        JOIN fetching_evidence.evidence_items e ON e.learner_id=r.aptem_id AND (
          r.source_ref='ev:' || e.evidence_id::text OR
          r.source_ref='asg:' || e.component_id::text || ':evidence:' || e.evidence_id::text OR
          r.source_ref='asg:' || e.component_id::text)
        WHERE r.aptem_id=%s AND r.id=ANY(%s) AND r.category='assignment' AND r.deleted_at IS NULL
        AND NOT EXISTS(SELECT 1 FROM "Audit".learner_evidence_overrides o
          WHERE o.learner_id=r.aptem_id AND NOT o.is_uploaded AND o.source_evidence_id::text=e.evidence_id::text
          AND (o.deleted_at IS NOT NULL OR o.archived_at IS NOT NULL))
        ORDER BY r.id,e.evidence_id''', [learner['aptem_id'], row_ids])
    # Respect deliberate document deletion from the other system.
    deleted = source_query(f'''SELECT manual_activity_id, blob_name FROM {DOCS}
        WHERE aptem_id=%s AND manual_activity_id=ANY(%s) AND deleted_at IS NOT NULL''',
        [learner['aptem_id'], row_ids])
    tombstones = {(d['manual_activity_id'], d['blob_name']) for d in deleted}
    result = []
    for item in evidence:
        name = item['evidence_name'] or f"Evidence {item['evidence_id']}"
        for index, kind in enumerate(('file', 'report', 'note')):
            blob = item.get(f'{kind}_blob')
            body = item.get('note_content') if kind == 'note' else None
            if not blob and not str(body or '').strip():
                continue
            if (item['row_id'], blob) in tombstones:
                continue
            extension = re.search(r'\.[A-Za-z0-9]{1,6}$', blob or '')
            stem = re.sub(r'\.[A-Za-z0-9]{1,6}$', '', name)
            label = f"Assessment report - {stem}{extension.group() if extension else '.pdf'}" if kind == 'report' else name
            if kind == 'note':
                label = f'{name} - reflection.txt'
            result.append({'id': -(item['evidence_id'] * 3 + index), 'row_id': item['row_id'], 'month': item['month'],
                'source_evidence_id': item['evidence_id'], 'source_kind': kind, 'display_name': label,
                'source_updated_at': item.get('source_updated_at'),
                'content_type': 'text/plain' if kind == 'note' else mimetypes.guess_type(blob or label)[0],
                'container': 'fetch-aptem-evidences', 'blob_name': blob, 'body': body})
    return result


def activity_row(learner, month, row_id):
    rows = source_query(f'''SELECT id, month, title, category, source_ref, group_id, activity_id
        FROM {ROWS} WHERE id=%s AND aptem_id=%s AND month=%s
        AND deleted_at IS NULL''', [row_id, learner['aptem_id'], month])
    return rows[0] if rows else None


@archived_document_reads()
def document(learner, doc_id):
    result = source_query(f'''SELECT d.id, d.container, d.blob_name, d.display_name,
        d.content_type, r.month FROM {DOCS} d JOIN {ROWS} r
        ON r.id=d.manual_activity_id AND r.aptem_id=d.aptem_id
        WHERE d.id=%s AND d.aptem_id=%s AND d.deleted_at IS NULL
        AND r.deleted_at IS NULL''', [doc_id, learner['aptem_id']])
    return result[0] if result else None
