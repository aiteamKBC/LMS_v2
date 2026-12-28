"""Read-only, meeting-specific monthly coursework for the Quality Hub worker."""
import json
import re
from html import unescape
from pathlib import PurePosixPath
from urllib.parse import unquote

from azure.core.exceptions import AzureError
from botocore.exceptions import BotoCoreError, ClientError
from django.conf import settings
from django.utils.html import strip_tags
from django.utils.text import get_valid_filename

from learner_api.assignment_content import extract_documents, MAX_DOWNLOAD
from learner_api.assignment_topics import topics_from_settings
from .hub_detail import params
from .hub_files import curriculum_bytes, require_s3
from .hub_sources import digest, lms


# Use the submitted topic, never a nearest date, another month's work, or a
# sibling topic. Only load the assigned week and the selected answer file.
ASSIGNMENTS = """
WITH booking AS (
 SELECT e.event_key, u.id AS enrolment, u."Learner_type" AS kind, l.programme_id,
        %s::timestamptz AS cutoff
 FROM "Learner".coach_calendar_event e
 JOIN "Learner".learners l ON l.id=e.learner_id
 JOIN enrolment."Created_users" u ON u.id=l.enrolment_id AND u.uuid=l.uuid
 WHERE e.id::text=%s AND e.learner_id::text=%s AND e.graph_event_id=%s
   AND lower(trim(e.owner_email))=%s AND e.event_type=%s AND e.scheduled_date=%s
   AND u.id=%s AND l.programme_id=%s AND e.event_type='mcr'
   AND lower(coalesce(e.status,'')) NOT IN ('missed','cancelled','canceled')
   AND nullif(trim(e.event_key),'') IS NOT NULL
)
SELECT s.id::text AS submission, s.submitted_at, s.assignment_topic_id AS topic,
 b.cutoff, CASE WHEN c.updated_at<=b.cutoff THEN c.copied_from_id
                ELSE cr.snapshot->>'copied_from_id' END AS copied_from_id,
 s.full_submission->>'assignmentQuestion' AS question,
 s.full_submission->>'assignmentAnswer' AS answer,
 s.full_submission#>>'{monthlyAssignment,answerFile,id}' IS NOT NULL AS has_file,
 f.original_filename, f.container, f.blob_name, f.size_bytes,
 c.id AS component, m.module_catalogue_id AS module, w.id AS week, b.programme_id AS programme,
 CASE WHEN c.updated_at<=b.cutoff THEN c.ksb_mappings
      WHEN cr.snapshot->>'module_catalogue_id'=m.module_catalogue_id
       AND cr.snapshot->>'week_id'=w.id AND cr.snapshot->>'type'='assignment'
       AND cr.snapshot->>'deleted_at' IS NULL THEN cr.snapshot->'ksb_mappings' END AS mappings,
 CASE WHEN c.updated_at<=b.cutoff THEN c.settings_json
      WHEN cr.snapshot->>'module_catalogue_id'=m.module_catalogue_id
       AND cr.snapshot->>'week_id'=w.id AND cr.snapshot->>'type'='assignment'
       AND cr.snapshot->>'deleted_at' IS NULL THEN cr.snapshot->'settings_json' END AS config,
 CASE WHEN w.updated_at<=b.cutoff THEN w.learning_outcomes
      WHEN wr.snapshot->>'module_catalogue_id'=m.module_catalogue_id
       AND wr.snapshot->>'deleted_at' IS NULL THEN wr.snapshot->'learning_outcomes' END AS outcomes
FROM booking b
JOIN "Learner".learning_reflection_submissions s ON s.learner_id::text=b.enrolment::text
 AND s.learner_kind=b.kind AND s.activity_type='assignment'
 AND s.full_submission#>>'{monthlyAssignment,meetingKey}'=b.event_key
 AND s.submitted_at<=b.cutoff AND s.status IN ('accepted','submitted_for_tutor_review','needs_revision','rejected')
JOIN curriculum.components c ON c.id=s.activity_id AND c.type='assignment'
 AND c.deleted_at IS NULL AND NOT c.is_programme_deleted AND c.created_at<=b.cutoff
JOIN curriculum.modules m ON m.module_catalogue_id=c.module_catalogue_id
 AND m.programme_id=b.programme_id AND m.deleted_at IS NULL AND NOT m.is_programme_deleted
JOIN curriculum.weeks w ON w.id=c.week_id AND w.module_catalogue_id=m.module_catalogue_id
 AND w.deleted_at IS NULL AND NOT w.is_programme_deleted AND w.created_at<=b.cutoff
LEFT JOIN LATERAL (
 SELECT snapshot FROM curriculum.record_revisions
 WHERE entity_type='component' AND entity_id=c.id AND created_at<=b.cutoff
 ORDER BY revision_no DESC LIMIT 1
) cr ON c.updated_at>b.cutoff
LEFT JOIN LATERAL (
 SELECT snapshot FROM curriculum.record_revisions
 WHERE entity_type='week' AND entity_id=w.id AND created_at<=b.cutoff
 ORDER BY revision_no DESC LIMIT 1
) wr ON w.updated_at>b.cutoff
LEFT JOIN "Learner".evidence_files f ON f.id::text=s.full_submission#>>'{monthlyAssignment,answerFile,id}'
 AND f.learner_id::text=s.learner_id::text AND f.learner_kind=s.learner_kind
 AND f.section_ref=c.id AND f.status='approved' AND f.uploaded_at<=s.submitted_at
 AND f.original_filename=s.full_submission#>>'{monthlyAssignment,answerFile,name}'
ORDER BY s.submitted_at, s.id
"""

UPLOAD = '/curriculum_api/curriculum/uploads/'
SOLUTION = re.compile(r'\b(?:model|sample|example|suggested)\s*(?:solutions?|answers?)\b|\bexemplar\b', re.I)
BRIEF = re.compile(r'\b(?:assignment|brief|task|questions?|instructions?)\b', re.I)


def decoded(value, expected):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return expected()
    return value if isinstance(value, expected) else expected()


def plain(value):
    return ' '.join(unescape(strip_tags(value)).split()) if isinstance(value, str) else ''


def resource_path(record, resource):
    # Do not follow author-entered URLs or use the learner's file paths.
    url = resource.get('url')
    if not isinstance(url, str) or not url.startswith(UPLOAD):
        return None
    tail = unquote(url[len(UPLOAD):])
    segments = tail.split('/')
    expected = [get_valid_filename(record[k]).strip('._-')[:96] for k in ('module', 'component')]
    if (len(segments) != 3 or segments[:2] != expected or any(s in ('', '.', '..') for s in segments)
            or re.search(r'[\\:?#\x00-\x1f]', tail)):
        return None
    return 'curriculum_component_uploads/' + tail


def document_text(record, path=None, *, stamp=None):
    from curriculum_api.upload_storage import open_stream
    from learner_api.evidence_storage import download_blob_bytes
    name = path or record['original_filename']
    if not name or PurePosixPath(name).suffix.lower() not in {'.pdf', '.docx', '.txt', '.pptx', '.xlsx'}:
        return ''
    if path and stamp is not None:
        size = stamp.size
        data = curriculum_bytes(path, stamp)
    elif path:
        source = open_stream(path, length=MAX_DOWNLOAD + 1)
        if not source:
            return ''
        chunks, size, _ = source
        if not 0 < size <= MAX_DOWNLOAD:
            return ''
        data = b''.join(chunks)
    else:
        if record.get('has_file'):
            require_s3(learner=True)
            if (record['container'] != settings.AZURE_APPROVED_CONTAINER or not record['blob_name']
                    or any(s in ('', '.', '..') for s in record['blob_name'].split('/'))):
                return ''
        size = record['size_bytes']
        if not size or not 0 < size <= MAX_DOWNLOAD:
            return ''
        data = download_blob_bytes(record['container'], record['blob_name'], max_bytes=MAX_DOWNLOAD)
    if len(data) != size:
        return ''
    parsed = extract_documents(data, name)
    if parsed['notices']:
        return ''  # Incomplete previews are not reliable reference material.
    return '\n'.join(d['text'] for d in parsed['documents']).strip()


def coursework(row, *, read_files, index=False, catalogue=(), transcript=''):
    from .hub_library import Library, teaching_context

    if row['kind'] != 'MCM' or row.get('block') or not row.get('ended') or not row.get('lms'):
        return []
    b = row['lms']
    records = lms(ASSIGNMENTS, [row['begins'], *params(row), b['enrolment_id'], b['programme_id']])
    library = Library(write=index, read_files=read_files)
    references = []
    for rec in records:
        cfg = decoded(rec['config'], dict)
        # Missing history must not become a synthetic legacy "Topic 1".
        topics = topics_from_settings(cfg) if cfg else []
        topic = next((t for t in topics if t['id'] == rec['topic']), None)
        if not topic and not rec['question']:
            continue
        item = {'source': digest([rec['submission'], rec['submitted_at'], rec['topic'], rec['component']]),
                'materials': [], 'unavailable': []}

        def add(kind, text):
            if text:
                item['materials'].append({'kind': kind, 'text': text})

        add('brief', plain(rec['question']))
        add('submission', plain(rec['answer']))
        if rec['has_file']:
            try:
                text = document_text(rec) if read_files else ''
            except (OSError, AzureError, ValueError, ClientError, BotoCoreError):
                text = ''
            if text:
                add('submittedFile', text)
            else:
                item['unavailable'].append('submittedFile')
        if not topic:
            item['unavailable'].append('topicResources')
            references.append(item)
            continue
        authored, missing = library.load([(rec, topic)])
        for material in authored:
            if (material['kind'] == 'brief' and plain(rec['question'])
                    and material['text'] == plain(topic['question'])):
                continue
            item['materials'].append(material)
        item['unavailable'].extend(missing)
        excerpts, missing = teaching_context(library, rec, row['begins'], item['materials'],
                                             catalogue=catalogue, transcript=transcript)
        # Week membership alone is insufficient for a model reference.
        item['materials'].extend(m for m in excerpts if m['via'])
        item['unavailable'].extend(missing)
        references.append(item)
    return references
