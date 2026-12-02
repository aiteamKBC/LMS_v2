"""Read-only, caller-owned parity checks. No connection creation or CLI.

Only use after target authorization. Use the same trusted relation allowlist
before/after, paused writes and read-only repeatable-read transactions. Digests
include every column and duplicate row without returning learner data to logs.
"""
import hashlib
from pathlib import Path

CHECKS = Path(__file__).with_name('migration_checks')


def relation_fingerprint(cursor, schema, table):
    # Names must come from an inspected inventory; quote even trusted names.
    qualified = '.'.join('"' + name.replace('"', '""') + '"' for name in (schema, table))
    cursor.execute(f'SELECT to_jsonb(t)::text FROM {qualified} t ORDER BY to_jsonb(t)::text COLLATE "C"')
    digest = hashlib.sha256()
    count = 0
    while rows := cursor.fetchmany(1000):
        for (value,) in rows:
            data = value.encode('utf-8')
            digest.update(len(data).to_bytes(8, 'big'))
            digest.update(data)
            count += 1
    return {'rows': count, 'sha256': digest.hexdigest()}


def reference_inventory(cursor):
    cursor.execute((CHECKS / '0008_references.sql').read_text(encoding='utf-8'))
    columns = [column[0] for column in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def relationship_errors(cursor):
    cursor.execute((CHECKS / '0008_relationship_parity.sql').read_text(encoding='utf-8'))
    return cursor.fetchall()
