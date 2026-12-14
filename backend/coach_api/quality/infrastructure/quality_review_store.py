"""One durable write in New era, separate from its rebuildable session caches."""
from contextlib import contextmanager
from hashlib import sha256
import atexit
import json
import logging
import os
import threading
import uuid

logger = logging.getLogger("coach_api.quality_review_store")
_read_pool = None
_read_pool_key = None
_read_pool_lock = threading.Lock()


def _reset_read_pool():
    global _read_pool, _read_pool_key, _read_pool_lock
    _read_pool = None
    _read_pool_key = None
    _read_pool_lock = threading.Lock()


if hasattr(os, 'register_at_fork'):
    os.register_at_fork(after_in_child=_reset_read_pool)


def _close_read_pool():
    if _read_pool is not None:
        _read_pool.close()


atexit.register(_close_read_pool)


def _reader_pool(dsn):
    """Bounded connections only; every checkout still queries current records."""
    from psycopg.rows import dict_row
    from psycopg_pool import ConnectionPool
    global _read_pool, _read_pool_key
    key = (os.getpid(), sha256(dsn.encode()).digest())
    with _read_pool_lock:
        if _read_pool is None or _read_pool_key != key:
            previous = _read_pool
            pool = ConnectionPool(dsn, name='quality-review-read', open=False,
                min_size=0, max_size=4, timeout=10, max_idle=60, max_lifetime=300, reconnect_timeout=10,
                check=ConnectionPool.check_connection,
                kwargs={'row_factory': dict_row, 'connect_timeout': 10, 'autocommit': True,
                        'prepare_threshold': None})
            pool.open()
            _read_pool, _read_pool_key = pool, key
            if previous is not None:
                previous.close()
        return _read_pool


class ReviewConflict(Exception):
    pass


class ReviewUnavailable(Exception):
    pass


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, default=str, separators=(',', ':')).encode()).hexdigest()


@contextmanager
def connect(*, write=False):
    from coach_api.recordings_saved_evidence import source_dsn
    import psycopg
    from psycopg.rows import dict_row
    dsn = source_dsn()
    if not dsn:
        raise ReviewUnavailable('The quality review store is not configured.')
    try:
        if not write:
            with _reader_pool(dsn).connection() as connection:
                with connection.transaction():
                    # Transaction-local protections survive transaction poolers
                    # and cannot leak to another reader or a later write.
                    connection.execute("SET TRANSACTION READ ONLY; SET LOCAL statement_timeout='5000ms'; SET LOCAL lock_timeout='2000ms'")
                    yield connection
            return
        # Opening the remote store can take longer than three seconds, even
        # when the saved review and its tables are available. Keep query and
        # lock deadlines separate from the connection handshake budget.
        with psycopg.connect(dsn, row_factory=dict_row, connect_timeout=10,
             options='-c default_transaction_read_only=' + ('off' if write else 'on')) as connection:
            connection.execute("SET LOCAL statement_timeout='5000ms'")
            connection.execute("SET LOCAL lock_timeout='2000ms'")
            yield connection
    except psycopg.Error as error:
        # Never return DSNs, SQL parameters or user evidence in an exception.
        logger.warning('Quality review database operation failed (%s, SQLSTATE %s).',
                       type(error).__name__, error.sqlstate or 'unavailable')
        raise ReviewUnavailable('Quality reviews could not be saved or loaded. Please retry.') from None


def _payload(row):
    if not row:
        return None
    value = row['payload']
    return json.loads(value) if isinstance(value, str) else value


def read_review(identity=None, review_id=None):
    with connect() as connection:
        return _payload(connection.execute('SELECT payload FROM lms_quality.review WHERE ' +
          ('identity=%s' if identity else 'id=%s'), [identity or review_id]).fetchone())


def needs_quality_ticket(form):
    criteria = (form or {}).get('criteria') if isinstance(form, dict) else None
    if not isinstance(criteria, dict):
        return False
    return any(item.get('rating') in TICKET_RATINGS for item in criteria.values() if isinstance(item, dict))


# Any Red or Amber criterion needs Quality Team follow-up.
TICKET_RATINGS = frozenset({'red', 'amber'})


def queues_quality_ticket(saved):
    """A completed coaching review with a Red or Amber rating has one ticket."""
    return (saved.get('status') == 'completed' and (saved.get('scope') or 'coaching') == 'coaching'
            and needs_quality_ticket(saved.get('form')))


def _ticket_queue_ready(connection):
    # Before coaching_quality_v5.sql is applied an audit save must still succeed.
    row = connection.execute("SELECT to_regclass('lms_quality.review_ticket') IS NOT NULL AS ready", []).fetchone()
    if not row or not row['ready']:
        logger.warning('Quality review saved without a ticket job: lms_quality.review_ticket is not installed (apply coaching_quality_v5.sql).')
        return False
    return True


def save_review(snapshot, *, expected, request_id, actor):
    from psycopg.types.json import Jsonb
    request_hash = digest([snapshot, expected, actor])
    with connect(write=True) as connection:
        # Existing retries return their exact saved revision, never another
        # user's result or a newly overwritten version.
        replay = connection.execute('SELECT request_hash,actor,payload FROM lms_quality.revision WHERE request_id=%s', [request_id]).fetchone()
        if replay:
            if replay['request_hash'] != request_hash or replay['actor'] != actor:
                raise ReviewConflict('This save identifier has already been used for a different change.')
            return _payload(replay)
        current = connection.execute('SELECT id,version,payload FROM lms_quality.review WHERE identity=%s', [snapshot['identity']]).fetchone()
        if current and current['version'] != expected or not current and expected != 0:
            raise ReviewConflict('This review changed in another window. Reload the saved version before saving again.')
        review_id = str(current['id']) if current else str(uuid.uuid4())
        image_ids = [identity for values in snapshot['form']['images'].values() for identity in values]
        if image_ids:
            images = connection.execute('SELECT id,section FROM lms_quality.image WHERE review_id=%s AND id=ANY(%s::uuid[])', [review_id,image_ids]).fetchall()
            allowed = {(str(row['id']),row['section']) for row in images}
            if any((identity,section) not in allowed for section,values in snapshot['form']['images'].items() for identity in values):
                raise ReviewConflict('A screenshot does not belong to this review and section.')
        attachments = read_evidence_rows(connection, review_id, snapshot['form'].get('attachments', {}))
        from datetime import datetime, timezone
        saved = {**snapshot, 'id':review_id, 'version':expected+1,
                 'updatedBy':actor, 'updatedAt':datetime.now(timezone.utc).isoformat()}
        # New reviews opt into the new PDF presentation. Existing reviews keep
        # their original layout, including later saves and first-time exports.
        # Take this only from the stored record, never from a caller's snapshot.
        saved.pop('pdfLayoutVersion', None)
        if not current:
            saved['pdfLayoutVersion'] = 3
        elif 'pdfLayoutVersion' in _payload(current):
            saved['pdfLayoutVersion'] = _payload(current)['pdfLayoutVersion']
        if 'attachments' in snapshot['form']:
            saved['evidenceFiles'] = [{key:row[key] for key in ('id','section','filename','size','contentType','hasPreview')} for row in attachments]
        learner = saved.get('learner') or {}
        params = [saved['coach']['email'],learner.get('id'),learner.get('name'),
                  saved['meeting']['startsAt'],saved['meeting']['endsAt'],saved['status'],saved['version'],Jsonb(saved),actor]
        if current:
            result = connection.execute('''UPDATE lms_quality.review SET coach_email=%s,learner_id=%s,learner_name=%s,
              starts_at=%s,ends_at=%s,status=%s,version=%s,payload=%s,updated_by=%s,updated_at=CURRENT_TIMESTAMP
              WHERE id=%s AND version=%s''', [*params,review_id,expected])
            if result.rowcount != 1:
                raise ReviewConflict('This review changed while saving. Reload the saved version.')
        else:
            result = connection.execute('''INSERT INTO lms_quality.review
              (coach_email,learner_id,learner_name,starts_at,ends_at,status,version,payload,updated_by,id,identity)
              VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(identity) DO NOTHING''', [*params,review_id,saved['identity']])
            if result.rowcount != 1:
                raise ReviewConflict('Another reviewer just created this review. Reload its saved version.')
        connection.execute('''INSERT INTO lms_quality.revision (review_id,version,request_id,request_hash,actor,payload)
          VALUES (%s,%s,%s,%s,%s,%s)''', [review_id,saved['version'],request_id,request_hash,actor,Jsonb(saved)])
        # Any completed coaching save with a Red or Amber rating gets one ticket
        # job if it has none yet (also when such a rating is added later). Existing
        # tickets are never closed, reopened or recreated here.
        if queues_quality_ticket(saved) and _ticket_queue_ready(connection):
            ticket_id = uuid.uuid5(uuid.NAMESPACE_URL, f'lms-quality-review:{review_id}')
            connection.execute('''INSERT INTO lms_quality.review_ticket (review_id,ticket_id)
              VALUES (%s,%s) ON CONFLICT (review_id) DO NOTHING''', [review_id, ticket_id])
        return saved


def list_reviews(start,end,coach='',status='',offset=0,search='',review_type='',pdf='',page_size=30):
    from coach_api.quality_review_types import type_sql
    where = """r.starts_at >= %s AND r.starts_at < %s AND
      (coalesce(r.payload->>'scope','coaching')='coaching' OR
       (r.payload->>'scope'='teaching' AND r.payload->>'lecture' IS NULL))"""
    params = [start,end]
    if coach:
        where += ' AND r.coach_email=%s'
        params.append(coach)
    if status:
        where += ' AND r.status=%s'
        params.append(status)
    if review_type:
        where += ' AND (' + type_sql('r') + ')=%s'
        params.append(review_type)
    if pdf:
        where += ' AND ' + ('NOT ' if pdf == 'missing' else '') + 'EXISTS (SELECT 1 FROM lms_quality.document d WHERE d.review_id=r.id)'
    if search:
        where += " AND (r.learner_name ILIKE %s ESCAPE '!' OR r.payload->'meeting'->>'title' ILIKE %s ESCAPE '!')"
        term='%'+search.replace('!','!!').replace('%','!%').replace('_','!_')+'%'
        params.extend([term,term])
    with connect() as connection:
        rows = connection.execute('''WITH paged AS (
          SELECT r.id,r.coach_email,r.learner_id,r.learner_name,r.starts_at,r.status,r.version,r.updated_at,r.payload
          FROM lms_quality.review r
          WHERE ''' + where + '''
          ORDER BY r.starts_at DESC,r.id
          LIMIT %s OFFSET %s
        )
        SELECT paged.id,paged.coach_email,paged.learner_id,paged.learner_name,paged.starts_at,paged.status,paged.version,paged.updated_at,
          paged.payload->'meeting'->>'title' AS title,paged.payload->'coach'->>'name' AS coach_name,paged.payload->'definition'->>'title' AS form_title,
          paged.payload->'reviewer'->>'name' AS reviewer_name,
          jsonb_array_length(paged.payload->'form'->'actions') AS action_count,'''+type_sql('paged')+''' AS review_type,
          (SELECT jsonb_build_object(
            'gold', count(*) FILTER (WHERE criterion.value->>'rating'='gold'),
            'green', count(*) FILTER (WHERE criterion.value->>'rating'='green'),
            'amber', count(*) FILTER (WHERE criterion.value->>'rating'='amber'),
            'red', count(*) FILTER (WHERE criterion.value->>'rating'='red'),
            'na', count(*) FILTER (WHERE criterion.value->>'rating'='na')
          ) FROM jsonb_each(COALESCE(paged.payload->'form'->'criteria','{}'::jsonb)) AS criterion(key,value)) AS rating_counts,
          (SELECT max(d.version) FROM lms_quality.document d WHERE d.review_id=paged.id) AS pdf_version
          FROM paged
          ORDER BY paged.starts_at DESC,paged.id''', [*params,page_size+1,offset]).fetchall()
    return rows[:page_size], offset+page_size if len(rows)>page_size else None


def effectiveness_reviews(offset=0, page_size=500):
    """Completed coaching judgements only, without learner or evidence payloads."""
    from coach_api.quality_review_types import type_sql
    with connect() as connection:
        rows = connection.execute('''SELECT r.id,r.coach_email,r.starts_at,
          r.payload->'coach'->>'name' AS coach_name,
          r.payload->'meeting'->>'id' AS meeting_id,
          r.payload->'meeting'->>'eventId' AS event_id,
          r.payload->'definition'->>'id' AS definition_id,
          r.payload->'definition'->>'title' AS form_title,
          r.payload->'definition'->'sections' AS sections,
          (SELECT jsonb_object_agg(criterion.key, jsonb_build_object('rating', criterion.value->>'rating'))
           FROM jsonb_each(COALESCE(r.payload->'form'->'criteria','{}'::jsonb)) AS criterion(key,value)
           WHERE criterion.value->>'rating' IN ('gold','green','amber','red')) AS criteria,
          ''' + type_sql('r') + ''' AS review_type
          FROM lms_quality.review r
          WHERE r.status='completed' AND COALESCE(r.payload->>'scope','coaching')='coaching'
          ORDER BY r.starts_at,r.id
          LIMIT %s OFFSET %s''', [page_size+1,offset]).fetchall()
    return rows[:page_size], offset+page_size if len(rows)>page_size else None


def save_image(review_id, section, filename, content):
    value_hash = sha256(content).hexdigest()
    with connect(write=True) as connection:
        # Review lock only covers the small image write, never external I/O.
        if not connection.execute('SELECT id FROM lms_quality.review WHERE id=%s FOR UPDATE', [review_id]).fetchone():
            raise ReviewConflict('Save the draft before attaching screenshots.')
        existing = connection.execute('SELECT id FROM lms_quality.image WHERE review_id=%s AND section=%s AND digest=%s', [review_id,section,value_hash]).fetchone()
        if existing:
            return str(existing['id'])
        count = connection.execute('SELECT count(*) AS total FROM lms_quality.image WHERE review_id=%s', [review_id]).fetchone()['total']
        if count >= 20:
            raise ReviewConflict('The screenshot limit for this review has been reached.')
        identity = str(uuid.uuid4())
        connection.execute('INSERT INTO lms_quality.image (id,review_id,section,digest,filename,content) VALUES (%s,%s,%s,%s,%s,%s)',
                           [identity,review_id,section,value_hash,filename,content])
        return identity


def read_image(review_id, image_id):
    with connect() as connection:
        return connection.execute('SELECT filename,content FROM lms_quality.image WHERE review_id=%s AND id=%s', [review_id,image_id]).fetchone()


def read_images(review_id, sections):
    identities=[identity for values in sections.values() for identity in values]
    if not identities:
        return {}
    with connect() as connection:
        rows=connection.execute('SELECT id,section,content FROM lms_quality.image WHERE review_id=%s AND id=ANY(%s::uuid[])',
          [review_id,identities]).fetchall()
    images={str(row['id']):row for row in rows}
    if any(identity not in images or images[identity]['section']!=section for section,values in sections.items() for identity in values):
        raise ReviewConflict('A saved screenshot is unavailable for this review version. Please retry.')
    return images


def _template_state(connection, kind=''):
    from coach_api.quality_form_definition import initial_state
    key=initial_state(kind)['id']
    row=connection.execute('SELECT payload FROM lms_quality.form_template WHERE id=%s',[key]).fetchone()
    if row:
        return _payload(row)
    if kind.startswith('FORM_'):
        from coach_api.quality_feedback_catalog import feedback_definition
        from coach_api.quality_review_template import InvalidReview
        if not feedback_definition(kind):
            raise InvalidReview('This quality form is not available. Choose a form from the library.')
    inherited=None
    if kind:
        inherited=_payload(connection.execute('SELECT payload FROM lms_quality.form_template WHERE id=%s',[initial_state()['id']]).fetchone())
    return initial_state(kind,inherited)


def read_template(kind=''):
    with connect() as connection:
        return _template_state(connection,kind)


def save_template(definition, *, expected, request_id, actor, publish=False):
    from datetime import datetime, timezone
    from copy import deepcopy
    from psycopg.types.json import Jsonb
    from coach_api.quality_form_definition import initial_state
    key=definition['id']
    request_hash=digest([definition,expected,actor,publish])
    with connect(write=True) as connection:
        replay=connection.execute('SELECT request_hash,actor,payload FROM lms_quality.form_revision WHERE request_id=%s',[request_id]).fetchone()
        if replay:
            if replay['request_hash']!=request_hash or replay['actor']!=actor:
                raise ReviewConflict('This form save identifier was used for another change.')
            return _payload(replay)
        row=connection.execute('SELECT payload FROM lms_quality.form_template WHERE id=%s',[key]).fetchone()
        from coach_api.quality_feedback_catalog import default_feedback
        kind=definition.get('reviewType','')
        current=_payload(row) or ({'id':key,'revision':0,'draft':deepcopy(definition),'published':deepcopy(definition),
            'publishedAt':None,'updatedAt':None,'reviewType':kind}
            if kind.startswith('FORM_') and not default_feedback(kind) else _template_state(connection,kind))
        if current['revision']!=expected:
            raise ReviewConflict('The form changed in another window. Reload it before saving.')
        stamp=datetime.now(timezone.utc).isoformat()
        saved={**current,'revision':expected+1,'draft':deepcopy(definition),'updatedAt':stamp,'updatedBy':actor}
        if publish:
            saved['published']={**deepcopy(definition),'version':current['published']['version']+1}
            saved['publishedAt']=stamp
        if row:
            result=connection.execute('''UPDATE lms_quality.form_template SET revision=%s,payload=%s,updated_at=CURRENT_TIMESTAMP
              WHERE id=%s AND revision=%s''',[expected+1,Jsonb(saved),key,expected])
        else:
            result=connection.execute('''INSERT INTO lms_quality.form_template(id,revision,payload)
              VALUES (%s,%s,%s) ON CONFLICT(id) DO NOTHING''',[key,expected+1,Jsonb(saved)])
        if result.rowcount!=1:
            raise ReviewConflict('Another editor saved this form. Reload the saved definition.')
        connection.execute('''INSERT INTO lms_quality.form_revision(template_id,revision,request_id,request_hash,actor,payload)
          VALUES (%s,%s,%s,%s,%s,%s)''',[key,expected+1,request_id,request_hash,actor,Jsonb(saved)])
        return saved


def read_revision(review_id, version):
    with connect() as connection:
        return _payload(connection.execute('SELECT payload FROM lms_quality.revision WHERE review_id=%s AND version=%s',
                                           [review_id,version]).fetchone())


def read_document(review_id, version):
    with connect() as connection:
        return connection.execute('SELECT filename,digest,content FROM lms_quality.document WHERE review_id=%s AND version=%s',
                                  [review_id,version]).fetchone()


def save_document(review, content):
    if not content.startswith(b'%PDF-') or len(content)>20*1024*1024:
        raise ReviewUnavailable('The generated quality PDF is invalid or too large.')
    filename=f'quality-check-{review["id"]}-v{review["version"]}.pdf'
    value_hash=sha256(content).hexdigest()
    with connect(write=True) as connection:
        # The immutable saved revision must already exist. Duplicate concurrent
        # PDF preparation keeps the first saved bytes for this version.
        row=connection.execute('SELECT payload FROM lms_quality.revision WHERE review_id=%s AND version=%s',
                               [review['id'],review['version']]).fetchone()
        snapshot=_payload(row)
        if not snapshot or snapshot['status']!='completed' or digest(snapshot)!=digest(review):
            raise ReviewConflict('The PDF does not match a completed saved review version.')
        connection.execute('''INSERT INTO lms_quality.document(review_id,version,filename,digest,content)
          VALUES (%s,%s,%s,%s,%s) ON CONFLICT(review_id,version) DO NOTHING''',
          [review['id'],review['version'],filename,value_hash,content])
        return connection.execute('SELECT filename,digest,content FROM lms_quality.document WHERE review_id=%s AND version=%s',
                                  [review['id'],review['version']]).fetchone()


def reviews_for_meeting(identity, offset=0):
    from coach_api.quality_review_types import type_sql
    with connect() as connection:
        rows=connection.execute('''SELECT r.id,r.learner_id,r.learner_name,r.status,r.version,r.updated_at,r.payload->'reviewer'->>'name' AS reviewer_name,r.payload->'definition'->>'title' AS form_title,'''+type_sql('r')+''' AS review_type,
          (SELECT max(d.version) FROM lms_quality.document d WHERE d.review_id=r.id) AS pdf_version
          FROM lms_quality.review r WHERE r.payload->'meeting'->>'id'=%s
          AND (coalesce(r.payload->>'scope','coaching')='coaching' OR
               (r.payload->>'scope'='teaching' AND r.payload->>'lecture' IS NULL))
          ORDER BY r.learner_name,r.id LIMIT 31 OFFSET %s''',[identity,offset]).fetchall()
    return rows[:30],offset+30 if len(rows)>30 else None


def form_catalog(*, editing=False, include_definitions=False):
    from coach_api.quality_feedback_catalog import default_summaries
    entries = {row['reviewType']:row for row in default_summaries()}
    if editing:
        entries.update({kind:{'reviewType':kind,'title':kind+' · Previous portfolio form','group':'Previous forms',
            'published':True,'revision':0,'legacy':True} for kind in ('MCM','PR')})
    with connect() as connection:
        rows = connection.execute('''SELECT payload->>'reviewType' AS kind,
            payload->'draft'->>'title' AS draft_title,payload->'published'->>'title' AS title,
            revision,payload->>'publishedAt' AS published_at'''
            + (''',payload''' if include_definitions else '')
            + ''' FROM lms_quality.form_template
            WHERE payload->>'reviewType' IS NOT NULL ORDER BY id LIMIT 501''').fetchall()
    if len(rows)>500:
        raise ReviewUnavailable('The form library is too large to load. Contact an administrator.')
    for row in rows:
        kind=row['kind']
        if kind in ('MCM','PR') and not editing:
            continue
        builtin=entries.get(kind)
        published=bool(row['published_at']) or bool(builtin and builtin['published'])
        if not editing and not published:
            continue
        entries[kind]={**(builtin or {'reviewType':kind,'group':'Custom forms','legacy':False}),
            'title':row['draft_title'] if editing else row['title'], 'published':published,'revision':row['revision']}
    catalog = list(entries.values())
    if not include_definitions:
        return catalog
    from coach_api.quality_form_definition import initial_state
    stored = {row['kind']: _payload(row) for row in rows if row['kind'] and row['payload']}
    templates = {kind: stored.get(kind) or initial_state(kind) for kind in entries}
    return catalog, templates


def read_evidence_rows(connection, review_id, sections, *, preview=False):
    identities=[identity for values in sections.values() for identity in values]
    if not identities:
        return []
    columns=',preview' if preview else ''
    rows=connection.execute('''SELECT id,section,filename,size,content_type,
        (preview IS NOT NULL) AS has_preview'''+columns+''' FROM lms_quality.evidence_file
        WHERE review_id=%s AND id=ANY(%s::uuid[])''',[review_id,identities]).fetchall()
    found={str(row['id']):row for row in rows}
    if any(identity not in found or found[identity]['section']!=section for section,values in sections.items() for identity in values):
        raise ReviewConflict('An evidence file does not belong to this review and question.')
    return [{**found[identity],'id':identity,'contentType':found[identity]['content_type'],
        'hasPreview':found[identity]['has_preview']} for identity in dict.fromkeys(identities)]


def read_evidence(review_id, sections):
    with connect() as connection:
        return read_evidence_rows(connection, review_id, sections, preview=True)


def save_evidence(review_id, section, filename, content, content_type, preview=None):
    value_hash=sha256(content).hexdigest()
    with connect(write=True) as connection:
        if not connection.execute('SELECT id FROM lms_quality.review WHERE id=%s FOR UPDATE',[review_id]).fetchone():
            raise ReviewConflict('Save a draft before attaching evidence.')
        existing=connection.execute('SELECT id,filename,size,content_type,(preview IS NOT NULL) AS has_preview FROM lms_quality.evidence_file WHERE review_id=%s AND section=%s AND digest=%s',
            [review_id,section,value_hash]).fetchone()
        if existing:
            return {'id':str(existing['id']),'section':section,'filename':existing['filename'],'size':existing['size'],
                'contentType':existing['content_type'],'hasPreview':bool(existing['has_preview'])}
        totals=connection.execute('SELECT count(*) AS total,coalesce(sum(size),0) AS bytes FROM lms_quality.evidence_file WHERE review_id=%s',[review_id]).fetchone()
        if totals['total']>=30 or totals['bytes']+len(content)>100*1024*1024:
            raise ReviewConflict('Use up to 30 evidence files and 100 MB per review, including saved versions.')
        identity=str(uuid.uuid4())
        connection.execute('''INSERT INTO lms_quality.evidence_file
            (id,review_id,section,filename,content_type,size,digest,content,preview)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
            [identity,review_id,section,filename,content_type,len(content),value_hash,content,preview])
        return {'id':identity,'section':section,'filename':filename,'size':len(content),
            'contentType':content_type,'hasPreview':bool(preview)}


def evidence_file(review_id, identity, *, preview=False):
    with connect() as connection:
        columns='filename,preview' if preview else 'filename,content_type,size,content'
        return connection.execute('SELECT '+columns+' FROM lms_quality.evidence_file WHERE review_id=%s AND id=%s',
            [review_id,identity]).fetchone()
