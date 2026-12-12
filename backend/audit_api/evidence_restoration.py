"""Pinned historical input substitution for assignment reconciliation only.

The private manifest is deployment configuration, never a learner-wide opt-out.
Unchanged restored inputs contribute their pre-restoration value; new evidence
and subsequent changes to reconciliation inputs use the normal rules.
"""

import hashlib
import json
from pathlib import Path

from django.core.management.base import CommandError


FIELDS = ('evidence_id', 'learner_id', 'component_id', 'evidence_kind',
          'file_blob', 'evidence_status', 'spent_time')


def load_manifest(path, sha256):
    if not path and not sha256:
        return None
    try:
        raw = Path(path).read_bytes()
        if not sha256 or hashlib.sha256(raw).hexdigest() != sha256:
            raise ValueError()
        manifest = json.loads(raw)
        if manifest['version'] != 1 or not manifest['branch_id'] or not manifest['database']:
            raise ValueError()
        seen = set()
        for pin in manifest['records']:
            after, before = pin['after'], pin['before']
            if set(after) != set(FIELDS) or (before is not None and set(before) != set(FIELDS)):
                raise ValueError()
            if type(after['evidence_id']) is not int or type(after['learner_id']) is not int:
                raise ValueError()
            if after['evidence_id'] in seen:
                raise ValueError()
            seen.add(after['evidence_id'])
            if before is not None and any(before[k] != after[k] for k in FIELDS[:3]):
                raise ValueError()
        if not seen:
            raise ValueError()
        return manifest
    except (OSError, TypeError, KeyError, ValueError):
        raise CommandError('Restoration manifest is missing, invalid or does not match its SHA256.') from None


def guarded_sql(sql, manifest):
    if manifest is None:
        return sql, []
    projection = 'jsonb_build_object(' + ','.join("'%s',e.%s" % (k, k) for k in FIELDS) + ')'
    prefix = '''with restoration_pins as (
        select * from jsonb_to_recordset(%s::jsonb) p("before" jsonb, "after" jsonb)
    ), effective_evidence as (
        select (jsonb_populate_record(NULL::fetching_evidence.evidence_items,
            case when ''' + projection + ''' = p."after" then p."before"
                 else to_jsonb(e) end)).*
        from fetching_evidence.evidence_items e
        left join restoration_pins p on e.evidence_id = (p."after"->>'evidence_id')::bigint
    ), accepted_files as ('''
    sql = sql.replace('with accepted_files as (', prefix, 1)
    sql = sql.replace('from fetching_evidence.evidence_items e\n        where',
                      'from effective_evidence e\n        where', 1)
    return sql, [json.dumps(manifest['records'])]


def validate_target(cursor, manifest):
    if manifest is None:
        return
    cursor.execute("SELECT current_database(), current_setting('neon.branch_id', true)")
    if tuple(cursor.fetchone()) != (manifest['database'], manifest['branch_id']):
        raise CommandError('Restoration manifest database/branch mismatch.')
