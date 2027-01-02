"""Query transport: database alias, per-request read reuse, the audit-source alias and the write transaction."""
import json
import re
from audit_api.db_source import resolve
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from threading import RLock

from django.db import connections, transaction
from old_otjh.previous_records.domain.record_tables import DB, SOURCE_DB


_query_alias = ContextVar('old_otjh_query_alias', default=None)
_read_scope = ContextVar('case_file_read_scope', default=None)


@contextmanager
def request_read_scope():
    """Opt-in reuse of identical repository SELECTs for one aggregate request.

    Results are copied because canonical projections enrich their input rows.
    Aliases and the effective journal SQL form part of the key. Never retain
    results between requests or cache a statement containing a write/lock.
    """
    from learner_api.studio_read_context import current_studio_read
    if current_studio_read() is not None and _read_scope.get() is not None:
        yield
        return
    token = _read_scope.set(({}, RLock()))
    try:
        yield
    finally:
        _read_scope.reset(token)


def query(sql, params=()):
    from learner_api.journal_sources import retained_journal_sql
    effective_sql = retained_journal_sql(sql)
    alias = _query_alias.get() or DB
    scope = _read_scope.get()
    read_only = bool(re.match(r'\s*(SELECT|WITH)\b', effective_sql, re.I)) and not re.search(
        r'\b(INSERT|UPDATE|DELETE|MERGE|FOR\s+SHARE|FOR\s+UPDATE|nextval|setval)\b', effective_sql, re.I)
    if scope is not None and read_only:
        cache, lock = scope
        key = (alias, effective_sql, json.dumps(params, default=str, sort_keys=True))
        with lock:
            if key not in cache:
                cache[key] = _query_rows(alias, effective_sql, params)
            return deepcopy(cache[key])
    if scope is not None:
        with scope[1]:
            scope[0].clear()
            return _query_rows(alias, effective_sql, params)
    return _query_rows(alias, effective_sql, params)


def _query_rows(alias, sql, params):
    with connections[alias].cursor() as cursor:
        from curriculum_api.catalogue.infrastructure.course_storage_reads import read_sql
        cursor.execute(read_sql(sql, connections[alias]), params)
        if cursor.description is None:
            return []
        columns = [col[0] for col in cursor.description]
        result = [dict(zip(columns, row)) for row in cursor.fetchall()]
        # The project registers text loaders for json/jsonb in AppConfig.ready.
        for row in result:
            for key in ('required_months', 'metadata'):
                if isinstance(row.get(key), str):
                    row[key] = json.loads(row[key])
        return result


def studio_query_batch(statements):
    """Independent canonical SELECTs, retaining alias/routing/request-cache keys."""
    from learner_api.studio_read_context import current_studio_read, read_batch
    from learner_api.journal_sources import retained_journal_sql
    alias = _query_alias.get() or DB
    scope = _read_scope.get()
    if current_studio_read() is None or scope is None or connections[alias].vendor != 'postgresql':
        return [query(sql, params) for sql, params in statements]
    prepared = [(retained_journal_sql(sql), params) for sql, params in statements]
    if any(not re.match(r'\s*SELECT\b', sql, re.I) or re.search(
            r'\b(INSERT|UPDATE|DELETE|MERGE|nextval|setval)\b|FOR\s+(SHARE|UPDATE)', sql, re.I)
            for sql, _ in prepared):
        raise ValueError('Studio batching accepts independent SELECTs only')
    keys = [(alias, sql, json.dumps(params, default=str, sort_keys=True)) for sql, params in prepared]
    cache, lock = scope
    with lock:
        missing = dict((key, statement) for key, statement in zip(keys, prepared) if key not in cache)
        if missing:
            from curriculum_api.catalogue.infrastructure.course_storage_reads import read_sql
            results = read_batch(connections[alias], [(read_sql(sql, connections[alias]), params)
                for sql, params in missing.values()])
            # Match _query_rows' registered JSON text-loader handling.
            for result in results:
                for row in result:
                    for field in ('required_months', 'metadata'):
                        if isinstance(row.get(field), str):
                            row[field] = json.loads(row[field])
            cache.update(zip(missing, results))
        return [deepcopy(cache[key]) for key in keys]


def source_query(sql, params=()):
    """Read the retained journal from the same database as Audit.

    Authentication, transitions and signatures remain on ``enrolment``.  The
    Last_audit/manual-ledger projection deliberately follows the ``audit``
    alias so Learner Monthly Logs cannot silently read a different snapshot.
    """
    token = _query_alias.set(resolve(SOURCE_DB))
    try:
        return query(sql, params)
    finally:
        _query_alias.reset(token)


def source_connection():
    return connections[resolve(SOURCE_DB)]


@contextmanager
def atomic():
    with transaction.atomic(using=DB):
        yield
        # The event is written before this transaction commits, so the worker
        # can never observe a refresh request for a write that later rolls back.
        # Raw source imports outside this workflow remain covered by the 30s
        # stale-read refresh and bounded reconciliation.
        from old_otjh.read_model import enqueue_record_monitor_refresh
        enqueue_record_monitor_refresh(reason='previous-record-write', using=DB)
