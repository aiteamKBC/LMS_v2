"""Authentic signatures, disposable PostgreSQL, installed Dev triggers; no shared writes.

Private source bundle comes from verified READ ONLY connections. The local
fixture copies the affected tables' columns, constraints, indexes and FK parent
rows, and installed signature/target triggers. It is not a full database clone.
"""
import argparse
from collections import deque
import hashlib
import importlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import traceback
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / 'backend'), str(ROOT / '.local/db04-e3-b-20261207')]
from inspect_source import connect
from learner_api.signature_references import verified_references, resolve

SIGNATURES = '"Learner".learner_monthly_signatures'
TARGETS = '"Learner".learner_monthly_targets'
PROGRESS = '"Learner".learner_progress_entries'
LEARNERS = '"Learner".learners'
QUALIFIED = r'(?P<schema>"[^"]+"|[A-Za-z_][\w]*)\.(?P<name>"[^"]+"|[A-Za-z_][\w]*)'


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def quoted(value):
    return '"' + value.replace('"', '""') + '"'


def capture_schema(db):
    functions, triggers = {}, []
    for table in (SIGNATURES, TARGETS):
        for row in db.execute('SELECT tgfoid,pg_get_triggerdef(oid) definition FROM pg_trigger '
                              'WHERE tgrelid=%s::regclass AND NOT tgisinternal', [table]):
            triggers.append(row['definition'])
            functions[row['tgfoid']] = None
    tables = {SIGNATURES, TARGETS, PROGRESS, LEARNERS}
    while any(value is None for value in functions.values()):
        for oid in [oid for oid, value in functions.items() if value is None]:
            definition = db.execute('SELECT pg_get_functiondef(%s) definition', [oid]).fetchone()['definition']
            functions[oid] = definition
            for match in re.finditer(QUALIFIED, definition):
                schema, name = match['schema'].strip('"'), match['name'].strip('"')
                relation = f'{quoted(schema)}.{quoted(name)}'
                table = db.execute('SELECT to_regclass(%s) value', [relation]).fetchone()['value']
                if table:
                    tables.add(relation)
                for child in db.execute('SELECT p.oid FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace '
                                         'WHERE n.nspname=%s AND p.proname=%s', [schema, name]):
                    functions.setdefault(child['oid'], None)
    definitions = {}
    queue = deque(tables)
    while queue:
        table = queue.popleft()
        oid = db.execute('SELECT %s::regclass::oid oid', [table]).fetchone()['oid']
        if oid in definitions:
            continue
        columns = db.execute('''SELECT a.attname name,format_type(a.atttypid,a.atttypmod) type,a.attgenerated generated,
            a.attnotnull required,pg_get_expr(d.adbin,d.adrelid) default_value
            FROM pg_attribute a LEFT JOIN pg_attrdef d ON d.adrelid=a.attrelid AND d.adnum=a.attnum
            WHERE a.attrelid=%s AND a.attnum>0 AND NOT a.attisdropped ORDER BY a.attnum''', [oid]).fetchall()
        constraints = db.execute('''SELECT conname name,contype kind,pg_get_constraintdef(oid) definition,
            confrelid parent_oid,confrelid::regclass::text parent,
            ARRAY(SELECT attname FROM unnest(conkey) WITH ORDINALITY k(num,pos)
              JOIN pg_attribute a ON a.attrelid=conrelid AND a.attnum=k.num ORDER BY pos) local_keys,
            ARRAY(SELECT attname FROM unnest(confkey) WITH ORDINALITY k(num,pos)
              JOIN pg_attribute a ON a.attrelid=confrelid AND a.attnum=k.num ORDER BY pos) parent_keys
            FROM pg_constraint WHERE conrelid=%s AND contype IN ('p','u','f','c')''', [oid]).fetchall()
        indexes = db.execute('''SELECT pg_get_indexdef(i.indexrelid) definition FROM pg_index i
            WHERE i.indrelid=%s AND NOT EXISTS(SELECT 1 FROM pg_constraint c WHERE c.conindid=i.indexrelid)''', [oid]).fetchall()
        definitions[oid] = dict(table=table, columns=columns, constraints=constraints, indexes=indexes)
        queue.extend(c['parent'] for c in constraints if c['kind'] == 'f')
    return definitions, list(functions.values()), triggers


def capture_rows(db, definitions, owner):
    rows = {oid: {} for oid in definitions}
    pending = deque()
    def add(oid, records):
        for record in records:
            key = digest(record)
            if key not in rows[oid]:
                rows[oid][key] = record
                pending.append((oid, record))
    for oid, definition in definitions.items():
        names = {c['name'] for c in definition['columns']}
        table = definition['table']
        if table == LEARNERS:
            records = db.execute(f'SELECT * FROM ONLY {table} WHERE id=%s', [owner['id']]).fetchall()
        elif 'learner_id' in names:
            # Archive audit signoffs identify the source owner, not profile ID.
            ident = str(owner['aptem_id']) if table.endswith('."monthly_audit_signoffs"') else owner['id']
            records = db.execute(f'SELECT * FROM ONLY {table} WHERE learner_id::text=%s', [str(ident)]).fetchall()
        else:
            records = []
        add(oid, records)
    while pending:
        oid, record = pending.popleft()
        for constraint in definitions[oid]['constraints']:
            if constraint['kind'] != 'f':
                continue
            values = [record[k] for k in constraint['local_keys']]
            if any(v is None for v in values):
                continue
            predicate = ' AND '.join(f'{quoted(k)}=%s' for k in constraint['parent_keys'])
            add(constraint['parent_oid'], db.execute(
                f'SELECT * FROM ONLY {constraint["parent"]} WHERE {predicate}', values).fetchall())
    return {oid: list(records.values()) for oid, records in rows.items()}


def load_fixture(local, definitions, functions, triggers, rows):
    local.execute('SET check_function_bodies=off')
    schemas = {d['table'].split('.')[0].strip('"') for d in definitions.values()} | {'Learner', 'Coach'}
    for schema in schemas:
        local.execute(f'CREATE SCHEMA IF NOT EXISTS {quoted(schema)}')
    for definition in definitions.values():
        columns = []
        for col in definition['columns']:
            default = col['default_value']
            columns.append(f'{quoted(col["name"])} {col["type"]}' + (' NOT NULL' if col['required'] else '')
                + (f' GENERATED ALWAYS AS ({default}) STORED' if col.get('generated') else
                   f' DEFAULT {default}' if default and 'nextval(' not in default else ''))
        local.execute(f'CREATE TABLE {definition["table"]} ({",".join(columns)})')
    for definition in functions:
        local.execute(definition)
    for oid, definition in definitions.items():
        table = definition['table']
        fields = ','.join(quoted(c['name']) for c in definition['columns'] if not c.get('generated'))
        for record in rows[oid]:
            local.execute(f'INSERT INTO {table} ({fields}) SELECT {fields} FROM jsonb_populate_record(NULL::{table},%s)',
                          [Jsonb(json.loads(json.dumps(record, default=str)))])
    for definition in definitions.values():
        for constraint in definition['constraints']:
            if constraint['kind'] != 'f':
                local.execute(f'ALTER TABLE {definition["table"]} ADD CONSTRAINT {quoted(constraint["name"])} {constraint["definition"]}')
        for index in definition['indexes']:
            local.execute(index['definition'])
    for definition in definitions.values():
        for constraint in definition['constraints']:
            if constraint['kind'] == 'f':
                local.execute(f'ALTER TABLE {definition["table"]} ADD CONSTRAINT {quoted(constraint["name"])} {constraint["definition"]}')
    for definition in triggers:
        local.execute(definition)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--folder', type=Path, required=True)
    parser.add_argument('--captured', action='store_true', help='Replay the same private schema/data capture')
    args = parser.parse_args()
    folder = args.folder.resolve()
    private = (Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups').resolve()
    if not folder.is_relative_to(private):
        raise ValueError('Restricted evidence folder required')
    bundle = json.loads((folder / 'source.private.json').read_text())
    source, target = bundle['production'], bundle['development']
    production = connect('production')
    try:
        originals = production.execute(f'SELECT * FROM {SIGNATURES} WHERE learner_id=%s ORDER BY id',
                                       [source['owner']['id']]).fetchall()
        if json.loads(json.dumps(originals, default=str)) != source['signatures']:
            raise ValueError('Authentic Production signatures changed since capture')
    finally:
        production.close()
    refs = [r for s in source['signatures'] for r in verified_references(
        s, source['owner'], target['owner'], source['progress'], target['progress'])]
    remote = connect('development')
    try:
        owner = remote.execute(f'SELECT * FROM ONLY {LEARNERS} WHERE id=%s', [target['owner']['id']]).fetchone()
        if str(owner['uuid']) != target['owner']['uuid']:
            raise ValueError('Owner drift')
        current_progress = remote.execute(f'SELECT * FROM {PROGRESS} WHERE learner_id=%s ORDER BY id',
                                          [owner['id']]).fetchall()
        if json.loads(json.dumps(current_progress, default=str)) != target['progress']:
            raise ValueError('Canonical destination progress changed since capture')
        if remote.execute(f'SELECT 1 FROM {SIGNATURES} WHERE learner_id=%s', [owner['id']]).fetchone():
            raise ValueError('Destination signature collision')
        next_id = remote.execute(f'SELECT coalesce(max(id),0)+1 value FROM {SIGNATURES}').fetchone()['value']
        destination_ids = {s['id']: next_id + i for i, s in enumerate(source['signatures'])}
        if args.captured:
            fixture = json.loads((folder / 'local-fixture.private.json').read_text())
            definitions = {int(k): v for k, v in fixture['definitions'].items()}
            rows = {int(k): v for k, v in fixture['rows'].items()}
            functions, triggers = fixture['functions'], fixture['triggers']
            generated = {(r['attrelid'], r['attname']): r['attgenerated'] for r in remote.execute(
                'SELECT attrelid,attname,attgenerated FROM pg_attribute WHERE attrelid=ANY(%s)', [list(definitions)])}
            for oid, definition in definitions.items():
                for col in definition['columns']:
                    col['generated'] = generated[oid, col['name']]
        else:
            definitions, functions, triggers = capture_schema(remote)
            rows = capture_rows(remote, definitions, owner)
    finally:
        remote.close()
    (folder / 'local-fixture.private.json').write_text(json.dumps(dict(
        definitions=definitions, functions=functions, triggers=triggers, rows=rows), default=str))
    data = folder / ('postgres-data-' + uuid4().hex[:8])
    initdb, pgctl = shutil.which('initdb'), shutil.which('pg_ctl')
    if not initdb or not pgctl or data.exists():
        raise RuntimeError('Fresh local PostgreSQL directory required')
    flags = {'creationflags': subprocess.CREATE_NO_WINDOW} if os.name == 'nt' else {}
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0)); port = sock.getsockname()[1]
    subprocess.run([initdb, '-D', str(data), '-U', 'postgres', '-A', 'trust', '--no-locale', '-E', 'UTF8'],
                   check=True, capture_output=True, **flags)
    with (folder / 'postgres-startup.log').open('wb') as log:
        subprocess.run([pgctl, '-D', str(data), '-l', str(folder / 'postgres.log'), '-o',
                        f'-h 127.0.0.1 -p {port}', '-w', 'start'], check=True,
                       stdout=log, stderr=log, timeout=60, **flags)
    try:
        with psycopg.connect(host='127.0.0.1', port=port, user='postgres', dbname='postgres',
                             row_factory=dict_row, autocommit=True) as local:
            check = local.execute("SELECT current_setting('data_directory') path,current_setting('neon.branch_id',true) branch").fetchone()
            if Path(check['path']).resolve() != data or check['branch']:
                raise RuntimeError('Disposable target verification failed')
            local.execute("SET TIME ZONE 'UTC'")
            load_fixture(local, definitions, functions, triggers, rows)
            migration = importlib.import_module('learner_api.migrations.0054_monthly_signature_progress_refs')
            local.execute(migration.SQL)
            def table_hash(table):
                return digest(sorted(json.dumps(r, default=str, sort_keys=True)
                    for r in local.execute(f'SELECT * FROM ONLY {table}').fetchall()))
            preserved = {d['table']: table_hash(d['table']) for d in definitions.values()
                if d['table'].replace('"', '') not in (
                    'Learner.learner_monthly_signatures', 'Learner.learner_monthly_targets',
                    'Coach.chart_input_revision')}
            baseline = local.execute(f'SELECT * FROM {PROGRESS} ORDER BY id').fetchall()
            with local.transaction():
                for signature in source['signatures']:
                    signature = {**signature, 'id': destination_ids[signature['id']]}
                    fields = ','.join(quoted(k) for k in signature)
                    local.execute(f'INSERT INTO {SIGNATURES} ({fields}) SELECT {fields} FROM '
                        f'jsonb_populate_record(NULL::{SIGNATURES},%s)', [Jsonb(signature)])
                for ref in refs:
                    ref['source_signature_id'] = ref['signature_id']
                    ref['signature_id'] = destination_ids[ref['signature_id']]
                    local.execute('INSERT INTO "Learner".monthly_signature_progress_refs '
                        '(signature_id,source_signature_id,original_progress_id,canonical_progress_id,verified_identity) VALUES (%s,%s,%s,%s,%s)',
                        [ref['signature_id'], ref['source_signature_id'], ref['original_progress_id'], ref['canonical_progress_id'], Jsonb(ref['verified_identity'])])
            restored = local.execute(f'SELECT * FROM {SIGNATURES} WHERE learner_id=%s ORDER BY id', [owner['id']]).fetchall()
            for original, actual in zip(source['signatures'], restored, strict=True):
                normalized = json.loads(json.dumps(actual, default=str))
                assert all(normalized[k] == v for k, v in original.items() if k != 'id'), 'Original signature changed'
            assert digest(baseline) == digest(local.execute(f'SELECT * FROM {PROGRESS} ORDER BY id').fetchall())
            assert preserved == {table: table_hash(table) for table in preserved}
            rejected = 0
            mutations = [
                ('DELETE FROM "Learner".monthly_signature_progress_refs', []),
                ('UPDATE "Learner".monthly_signature_progress_refs SET canonical_progress_id=canonical_progress_id', [])]
            for signature in restored:
                mutations.extend([
                    (f'UPDATE {SIGNATURES} SET signature_data=%s WHERE id=%s', ['{}', signature['id']]),
                    (f'UPDATE {SIGNATURES} SET snapshot_digest=%s WHERE id=%s', ['changed', signature['id']]),
                    (f'UPDATE {SIGNATURES} SET signed_at=now() WHERE id=%s', [signature['id']]),
                    (f'DELETE FROM {SIGNATURES} WHERE id=%s', [signature['id']])])
            for sql, params in mutations:
                try:
                    with local.transaction(force_rollback=True):
                        local.execute(sql, params)
                except psycopg.Error:
                    rejected += 1
            assert rejected == len(mutations), 'A protected write was allowed'
            for ref in refs:
                assert resolve(owner, ref['signature_id'], ref['original_progress_id'],
                    lambda sql, params: local.execute(sql, params).fetchall()) == ref['canonical_progress_id']
            targets = local.execute(f'SELECT * FROM {TARGETS} WHERE learner_id=%s ORDER BY id', [owner['id']]).fetchall()
            from learner_api.finalization_locks import signed_scopes
            from psycopg.rows import tuple_row
            with local.cursor(row_factory=tuple_row) as cursor:
                assert signed_scopes(cursor, [(owner['id'], s['report_month']) for s in restored]) == {
                    (owner['id'], s['report_month']) for s in restored}
            (folder / 'restored.private.json').write_text(json.dumps(dict(signatures=restored, targets=targets, references=refs), default=str))
            summary = dict(status='PASS', signatures=len(restored), references=len(refs),
                direct=sum(r['original_progress_id'] == r['canonical_progress_id'] for r in refs),
                mapped=sum(r['original_progress_id'] != r['canonical_progress_id'] for r in refs),
                signature_integrity=True, progress_unchanged=True, signed_scopes_protected=True,
                rejected_protected_writes=rejected,
                preserved_related_tables=len(preserved),
                installed_triggers=len(triggers), fixture_tables=len(definitions), shared_writes=False)
            (folder / 'isolated-summary.json').write_text(json.dumps(summary, indent=2))
            print(json.dumps(summary))
    finally:
        subprocess.run([pgctl, '-D', str(data), '-m', 'fast', '-w', 'stop'], check=True, capture_output=True, **flags)


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        if '--folder' in sys.argv:
            path = Path(sys.argv[sys.argv.index('--folder') + 1]).resolve()
            if path.is_relative_to((Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups').resolve()):
                (path / 'rehearsal-error.private.txt').write_text(traceback.format_exc(), encoding='utf-8')
        print(json.dumps({'status': 'FAIL', 'error': type(error).__name__,
            'frames': [(Path(f.filename).name, f.lineno) for f in traceback.extract_tb(error.__traceback__)[-5:]]}))
        raise SystemExit(1)
