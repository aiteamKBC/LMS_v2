"""Session attachment files: bounded spooling and the saved artifact identity.

Used by the upload endpoint and the Teams chat attachment import.
"""
import hashlib
import json
import tempfile
from pathlib import PurePosixPath

from django.db import connections, transaction
from django.utils import timezone

from ...meetings.infrastructure.session_attachment_policy import AttachmentError, MAX_FILE_BYTES, artifact_id, content_type, filename


def prepare_file(stream, name):
    """Bounded disk spool, SHA256 identity, and no trust in a browser's MIME header."""
    name = filename(name)
    digest, size = hashlib.sha256(), 0
    copy = tempfile.TemporaryFile()
    try:
        for part in iter(lambda: stream.read(64 * 1024), b''):
            size += len(part)
            if size > MAX_FILE_BYTES:
                raise AttachmentError('Session attachments must be 50 MB or smaller.')
            digest.update(part); copy.write(part)
        if not size:
            raise AttachmentError('The attachment is empty.')
        copy.seek(0)
        header = copy.read(8)
        extension = PurePosixPath(name).suffix.lower()
        if extension == '.pdf' and not header.startswith(b'%PDF-'):
            raise AttachmentError('The file is not a valid PDF.')
        if extension in ('.docx', '.pptx', '.xlsx', '.odt', '.odp', '.ods') and not header.startswith(b'PK\x03\x04'):
            raise AttachmentError('The file is not a valid Office document.')
        copy.seek(0)
        return copy, name, digest.hexdigest(), size
    except Exception:
        copy.close()
        raise


def save_file(occurrence, stream, name, *, source_reference='', created_at=None):
    from ...meetings.infrastructure.session_attachment_storage import store
    from ...session_results import read
    copy, name, digest, size = prepare_file(stream, name)
    ident = artifact_id(occurrence['id'], digest)
    path = ('session-attachments/' + hashlib.sha256(str(occurrence['id']).encode()).hexdigest()
            + '/' + digest + PurePosixPath(name).suffix.lower())
    meta = {'fileName': name, 'contentType': content_type(name), 'sizeBytes': size,
            'sha256': digest, 'sourceReferences': [source_reference] if source_reference else []}
    try:
        # Save identity before storage I/O. Retrying a lost response uses one object.
        with transaction.atomic(using='default'), connections['default'].cursor() as cursor:
            cursor.execute('''SELECT id FROM curriculum.live_session_occurrences
                WHERE id=%s AND live_session_id=%s FOR KEY SHARE''', [occurrence['id'], occurrence['live_session_id']])
            if not cursor.fetchone():
                raise AttachmentError('Session not found.')
            cursor.execute('''INSERT INTO curriculum.live_session_artifacts
                (id,occurrence_id,artifact_type,graph_artifact_id,content_url,call_id,content_correlation_id,
                 metadata,created_datetime,created_at,updated_at)
                VALUES (%s,%s,'attachment',%s,'','','',%s::jsonb,%s,now(),now()) ON CONFLICT(id) DO NOTHING''',
                [ident, occurrence['id'], 'sha256:' + digest, json.dumps({'lmsSessionAttachment': meta}), created_at or timezone.now()])
            cursor.execute('''SELECT metadata FROM curriculum.live_session_artifacts
                WHERE id=%s AND occurrence_id=%s AND artifact_type='attachment' FOR UPDATE''', [ident, occurrence['id']])
            current = cursor.fetchone()
            if not current:
                raise AttachmentError('The saved file identity belongs to another session.')
            saved = current[0] if isinstance(current[0], dict) else json.loads(current[0])
            references = saved['lmsSessionAttachment'].setdefault('sourceReferences', [])
            if source_reference and source_reference not in references and len(references) < 1000:
                references.append(source_reference)
                cursor.execute('UPDATE curriculum.live_session_artifacts SET metadata=%s::jsonb,updated_at=now() WHERE id=%s',
                               [json.dumps(saved), ident])
            cursor.execute('''INSERT INTO curriculum.session_result_archive
                (artifact_id,occurrence_id,container,blob_name,status,last_error)
                VALUES (%s,%s,'',%s,'pending','') ON CONFLICT(artifact_id) DO NOTHING''', [ident, occurrence['id'], path])
        existing = read('''SELECT status,blob_name FROM curriculum.session_result_archive WHERE artifact_id=%s
            AND occurrence_id=%s''', [ident, occurrence['id']])
        if existing and existing[0]['status'] == 'ready':
            return ident
        if existing:
            path = existing[0]['blob_name']
            meta = saved['lmsSessionAttachment']
        try:
            container = store(copy, path, meta['contentType'], digest, size)
            with connections['default'].cursor() as cursor:
                cursor.execute('''UPDATE curriculum.session_result_archive SET container=%s,blob_name=%s,
                    status='ready',last_error='',updated_at=now() WHERE artifact_id=%s AND occurrence_id=%s''',
                    [container, path, ident, occurrence['id']])
        except Exception:
            with connections['default'].cursor() as cursor:
                cursor.execute('''UPDATE curriculum.session_result_archive SET status='failed',
                    last_error='Attachment storage needs retry.',updated_at=now()
                    WHERE artifact_id=%s AND occurrence_id=%s AND status<>'ready' ''', [ident, occurrence['id']])
            raise AttachmentError('The attachment could not be saved. Retry the same file.') from None
        return ident
    finally:
        copy.close()
