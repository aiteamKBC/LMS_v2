"""Restore per-learner coach corrections with verified owner and session links."""
import argparse
from collections import Counter
import json
import os
import hashlib
from datetime import datetime, timezone
from psycopg.types.json import Jsonb
from psycopg.conninfo import conninfo_to_dict, make_conninfo
import sync_shared_learner_attendance as core

TABLE = '"Coach".coach_attendance_adjustment'


def utc_timestamp(value):
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed.isoformat()


def actor_matches(saved, intended):
    return all(datetime.fromisoformat(saved[k]) == datetime.fromisoformat(v)
               if k in {'created_at', 'updated_at'} else saved[k] == v
               for k, v in intended.items())


def snapshot(db):
    return {r['row']['id']: r['row'] for r in db.execute('SELECT to_jsonb(t) row FROM ' + TABLE + ' t')}


def external_register():
    values = dict(os.environ)
    for line in (core.ROOT / 'backend/.env').read_text(encoding='utf-8-sig').splitlines():
        if '=' in line and not line.strip().startswith('#'):
            k, v = line.split('=', 1)
            values.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    dsn = values.get('KBC_ATTENDANCE_DATABASE_URL')
    if not dsn:
        options = conninfo_to_dict(values['KBCDATABASE'])
        options['dbname'] = values.get('KBC_ATTENDANCE_DATABASE', 'AiTeamKBC')
        dsn = make_conninfo(**options)
    db = core.psycopg.connect(dsn, row_factory=core.dict_row, connect_timeout=15,
        options='-c default_transaction_read_only=on')
    db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
    identity = db.execute("SELECT current_database() db,current_setting('transaction_read_only') ro").fetchone()
    if identity != {'db': 'AiTeamKBC', 'ro': 'on'}:
        db.close()
        raise RuntimeError('Unexpected external attendance target')
    db.execute("SET LOCAL statement_timeout='60s'")
    return db


def prepare(p, d, external):
    po, do = core.owners(p), core.owners(d)
    shared = po.keys() & do.keys()
    by_id = {r['id']: uuid for uuid, r in po.items() if uuid in shared}
    before = snapshot(d)
    existing = {(r['learner_id'], r['source'], r['source_id']): r for r in before.values()}
    coaches = {}
    for row in d.execute('SELECT id,lower(trim(email)) email FROM curriculum.coaches'):
        coaches.setdefault(row['email'], []).append(row['id'])
    query = 'SELECT id,live_session_id,graph_event_id,scheduled_start,scheduled_end FROM curriculum.live_session_occurrences'
    op, od = ({r['id']: r for r in db.execute(query)} for db in (p, d))
    columns = {r['column_name'] for r in d.execute("SELECT column_name FROM information_schema.columns WHERE table_schema='Coach' AND table_name='coach_attendance_adjustment'")}
    operations, held, historical = [], Counter(), {}
    for source in snapshot(p).values():
        uuid = by_id.get(source['learner_id'])
        if uuid is None:
            continue
        if source.get('learner_profile_link_id') not in (None, po[uuid]['id']):
            held['source_owner_link'] += 1
            continue
        owner = do[uuid]
        old = existing.get((owner['id'], source['source'], source['source_id']))
        relevant = ('status', 'is_deleted', 'session_date', 'module_name', 'session_title')
        if old and all(source[k] == old[k] for k in relevant):
            continue
        mapped_coaches = coaches.get((source['owner_email'] or '').strip().lower(), [])
        email = (source['owner_email'] or '').strip().lower()
        if (not mapped_coaches and email and '@' in email) or (not email and len(mapped_coaches) != 1):
            # An original administrative actor is an attribution reference, not
            # a newly authorized coach. Existing directory code excludes both
            # access-disabled and directory-hidden historical identities.
            actor_id = 'ATTENDANCE-HISTORY-' + hashlib.sha256((email or 'unattributed-production').encode()).hexdigest()[:24]
            collision = d.execute('SELECT email FROM curriculum.coaches WHERE id=%s', [actor_id]).fetchone()
            if collision:
                held['historical_identity_collision'] += 1
                continue
            historical.setdefault(actor_id, dict(id=actor_id,
                name=email or 'Unattributed production attendance', email=email,
                status='inactive', staff_user_id=None, staff_uuid=None, staff_status=None,
                coach_access_enabled=False, directory_visible=False,
                created_at=utc_timestamp(source['created_at']), updated_at=utc_timestamp(source['updated_at'])))
            mapped_coaches = [actor_id]
        if len(mapped_coaches) != 1:
            held['coach_mapping'] += 1
            continue
        reference = None
        if source['source'] == 'microsoft-teams':
            reference = op.get(source['source_id'])
            if not reference or od.get(source['source_id']) != reference:
                held['missing_or_changed_occurrence'] += 1
                continue
        elif source['source'] == 'kbc-attendance':
            reference = external.execute('SELECT "key","ID"::text owner,"date" FROM public.kbc_attendance WHERE "key"=%s', [source['source_id']]).fetchall()
            if len(reference) != 1 or reference[0]['owner'] != str(po[uuid]['aptem_id']) or po[uuid]['aptem_id'] != owner['aptem_id']:
                held['legacy_owner_mapping'] += 1
                continue
        else:
            held['unsupported_source'] += 1
            continue
        values = {k: v for k, v in source.items() if k in columns and k != 'id'}
        values.update(learner_id=owner['id'], coach_id=mapped_coaches[0])
        if old:
            values['created_at'] = old['created_at']
        operations.append({'uuid': uuid, 'source': source, 'before': old, 'values': values, 'reference': reference})
    needed = {r['values']['coach_id'] for r in operations}
    return operations, dict(held), before, do, {k:v for k,v in historical.items() if k in needed}


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--rehearse', action='store_true')
    mode.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    p, d, external = core.connect('production'), core.connect('development'), external_register()
    try:
        operations, held, before, owners, historical = prepare(p, d, external)
        summary = {'inserts': sum(r['before'] is None for r in operations),
                   'updates': sum(r['before'] is not None for r in operations),
                   'learners': len({r['uuid'] for r in operations}), 'held': held,
                   'disabled_historical_actors': len(historical)}
        folder = core.private_folder()
        (folder / 'correction-plan.private.json').write_text(json.dumps(operations, default=str), encoding='utf-8')
        print(json.dumps({**summary, 'private_folder': str(folder)}), flush=True)
        if not operations or not (args.rehearse or args.apply):
            return
        d.rollback()
        d.execute('SET TRANSACTION ISOLATION LEVEL READ COMMITTED READ WRITE')
        d.execute("SET LOCAL lock_timeout='5s'")
        d.execute('LOCK TABLE ' + TABLE + ',"Learner".learners,curriculum.coaches,curriculum.live_session_occurrences IN SHARE ROW EXCLUSIVE MODE')
        if snapshot(d) != before or core.owners(d) != owners:
            raise RuntimeError('Destination changed after preview')
        repeated, repeated_held, _, _, repeated_historical = prepare(p, d, external)
        if repeated != operations or repeated_held != held or repeated_historical != historical:
            raise RuntimeError('Correction mapping changed')
        protected = core.protected_state(d)
        learner_state = d.execute('SELECT md5(jsonb_agg(to_jsonb(t) ORDER BY id)::text) hash FROM ONLY "Learner".learners t').fetchone()
        coaches_before = {r['row']['id']: r['row'] for r in d.execute('SELECT to_jsonb(t) row FROM curriculum.coaches t')}
        for actor in historical.values():
            fields = core.sql.SQL(',').join(map(core.sql.Identifier, sorted(actor)))
            saved = d.execute(core.sql.SQL('INSERT INTO curriculum.coaches ({}) SELECT {} FROM jsonb_populate_record(NULL::curriculum.coaches,%s) RETURNING to_jsonb(coaches) row').format(fields,fields), [Jsonb(actor)]).fetchone()['row']
            if not actor_matches(saved, actor):
                raise RuntimeError('Historical actor verification failed')
        receipt = []
        for operation in operations:
            values = operation['values']
            fields = sorted(values)
            identifiers = core.sql.SQL(',').join(map(core.sql.Identifier, fields))
            if operation['before']:
                query = core.sql.SQL('UPDATE ' + TABLE + ' t SET {} FROM jsonb_populate_record(NULL::' + TABLE + ',%s) v WHERE t.id=%s RETURNING to_jsonb(t) row').format(
                    core.sql.SQL(',').join(core.sql.SQL('{}=v.{}').format(core.sql.Identifier(k), core.sql.Identifier(k)) for k in fields))
                params = [Jsonb(values), operation['before']['id']]
            else:
                query = core.sql.SQL('INSERT INTO ' + TABLE + ' ({}) SELECT {} FROM jsonb_populate_record(NULL::' + TABLE + ',%s) RETURNING to_jsonb(coach_attendance_adjustment) row').format(identifiers, identifiers)
                params = [Jsonb(values)]
            saved = d.execute(query, params).fetchone()['row']
            if any(saved[k] != v for k, v in values.items()):
                raise RuntimeError('Stored correction mismatch')
            receipt.append(saved)
        touched = {r['id'] for r in receipt}
        if {k: v for k, v in snapshot(d).items() if k not in touched} != {k: v for k, v in before.items() if k not in touched}:
            raise RuntimeError('Unrelated corrections changed')
        ids = sorted({r['learner_id'] for r in receipt})
        for fn in ['"Learner".invalidate_monthly_actuals', '"Learner".invalidate_coach_activity', '"Coach".invalidate_chart_inputs']:
            d.execute('SELECT ' + fn + '(%s::bigint[])', [ids])
        if core.protected_state(d) != protected or d.execute('SELECT md5(jsonb_agg(to_jsonb(t) ORDER BY id)::text) hash FROM ONLY "Learner".learners t').fetchone() != learner_state:
            raise RuntimeError('Protected history or learner plans changed')
        if {r['row']['id']:r['row'] for r in d.execute('SELECT to_jsonb(t) row FROM curriculum.coaches t') if r['row']['id'] not in historical} != coaches_before:
            raise RuntimeError('An existing coach identity changed')
        fresh = core.connect('production')
        try:
            current = snapshot(fresh)
            if any(current.get(r['source']['id']) != r['source'] for r in operations):
                raise RuntimeError('Production correction changed')
        finally:
            fresh.close()
        (folder / 'correction-validated.private.json').write_text(json.dumps(receipt), encoding='utf-8')
        (folder / 'historical-actors.private.json').write_text(json.dumps(historical), encoding='utf-8')
        if args.apply:
            d.commit()
            actual = snapshot(d)
            if any(actual.get(r['id']) != r for r in receipt):
                raise RuntimeError('Postcommit correction mismatch')
            for actor in historical.values():
                saved = d.execute('SELECT to_jsonb(t) row FROM curriculum.coaches t WHERE id=%s', [actor['id']]).fetchone()['row']
                if not actor_matches(saved, actor):
                    raise RuntimeError('Postcommit historical actor mismatch')
        else:
            d.rollback()
        status = 'COMMITTED_AND_VERIFIED' if args.apply else 'REHEARSED_ROLLED_BACK'
        (folder / 'correction-status.json').write_text(json.dumps({'status': status, **summary}), encoding='utf-8')
        print(json.dumps({'status': status}), flush=True)
    finally:
        p.close()
        d.close()
        external.close()


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(json.dumps({'status': 'FAILED', 'error': type(error).__name__,
                          'guard': str(error) if type(error) is RuntimeError else None}), flush=True)
        raise SystemExit(1)
