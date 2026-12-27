"""Copy imported review status/date only; preserve history and feedback outbox."""
import argparse
import json
from collections import Counter
from psycopg import sql
from psycopg.types.json import Jsonb
import sync_shared_learner_attendance as core

FIELDS = ('id', 'learner_id', 'aptem_review_id', 'review_type', 'planned_scheduled_date', 'status', 'completed_date')
MUTABLE = ('status', 'completed_date')
TABLE = '"Learner".reviews'
OUTBOX = '"Feedback".review_feedback_outbox'


def records(db):
    return db.execute('SELECT ' + ','.join(FIELDS) + ' FROM ' + TABLE).fetchall()


def prepare(p, d):
    po, do = core.owners(p), core.owners(d)
    shared = po.keys() & do.keys()
    indexes = []
    for db, owners in ((p, po), (d, do)):
        ids = {r['id']: uuid for uuid, r in owners.items() if uuid in shared}
        index = {}
        for row in records(db):
            if row['learner_id'] not in ids:
                continue
            key = (ids[row['learner_id']], row['aptem_review_id'])
            if key in index:
                raise RuntimeError('Ambiguous imported review identity')
            index[key] = row
        indexes.append(index)
    source, target = indexes
    operations, held = [], Counter()
    for key, row in source.items():
        old = target.get(key)
        if not old:
            held['missing_review'] += 1
            continue
        if any(row[k] != old[k] for k in ('review_type', 'planned_scheduled_date')):
            held['different_review_schedule_or_type'] += 1
            continue
        if any(row[k] != old[k] for k in MUTABLE):
            operations.append({'uuid': key[0], 'source': row, 'before': old})
    return operations, dict(held)


def immutable_state(db):
    return db.execute('''SELECT count(*) n,md5(coalesce(string_agg(h,',' ORDER BY h),'')) hash
        FROM (SELECT md5((to_jsonb(r)-'status'-'completed_date')::text) h FROM "Learner".reviews r) x''').fetchone()


def outbox_state(db):
    return {r['row']['source_review_id']: r['row'] for r in db.execute('SELECT to_jsonb(r) row FROM ' + OUTBOX + ' r')}


def main():
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--apply', action='store_true')
    modes.add_argument('--rehearse', action='store_true')
    args = parser.parse_args()
    p, d = core.connect('production'), core.connect('development')
    try:
        operations, held = prepare(p, d)
        folder = core.private_folder()
        (folder / 'review-status-preimages.private.json').write_text(json.dumps(operations, default=str), encoding='utf-8')
        print(json.dumps({'updates': len(operations), 'learners': len({r['uuid'] for r in operations}), 'held': held, 'folder': str(folder)}), flush=True)
        if not (args.apply or args.rehearse) or not operations:
            return
        if held:
            raise RuntimeError('Review scope contains unresolved references')
        d.rollback()
        d.execute('SET TRANSACTION ISOLATION LEVEL READ COMMITTED READ WRITE')
        d.execute("SET LOCAL lock_timeout='5s'")
        d.execute('LOCK TABLE ' + TABLE + ',' + OUTBOX + ' IN SHARE ROW EXCLUSIVE MODE')
        if prepare(p, d) != (operations, held):
            raise RuntimeError('Review records changed after preview')
        before = {r['id']: r for r in records(d)}
        immutable, protected, outbox = immutable_state(d), core.protected_state(d), outbox_state(d)
        ids = [r['before']['id'] for r in operations]
        (folder / 'feedback-outbox-preimages.private.json').write_text(json.dumps({k:v for k,v in outbox.items() if k in ids}), encoding='utf-8')
        for op in operations:
            row = op['source']
            d.execute('UPDATE ' + TABLE + ' SET status=%s,completed_date=%s WHERE id=%s', [row['status'], row['completed_date'], op['before']['id']])
        # The trigger queues feedback. Remove only our newly inserted queue rows,
        # and restore the exact pre-existing queue state before commit/visibility.
        new_ids = [k for k in ids if k not in outbox]
        if new_ids:
            d.execute('DELETE FROM ' + OUTBOX + ' WHERE source_review_id=ANY(%s)', [new_ids])
        for key in ids:
            if key in outbox:
                d.execute('''UPDATE "Feedback".review_feedback_outbox o
                    SET requested_version=v.requested_version,processed_version=v.processed_version,
                        requested_at=v.requested_at,processed_at=v.processed_at
                    FROM jsonb_populate_record(NULL::"Feedback".review_feedback_outbox,%s) v
                    WHERE o.source_review_id=v.source_review_id''', [Jsonb(outbox[key])])
        expected = dict(before)
        for op in operations:
            expected[op['before']['id']] = {**op['before'], **{k:op['source'][k] for k in MUTABLE}}
        def verify():
            if {r['id']:r for r in records(d)} != expected or immutable_state(d) != immutable:
                raise RuntimeError('Unrelated review data changed')
            if outbox_state(d) != outbox or core.protected_state(d) != protected:
                raise RuntimeError('Feedback queue or signed history changed')
        verify()
        fresh = core.connect('production')
        try:
            source_rows = {r['id']:r for r in records(fresh)}
            if any(source_rows.get(op['source']['id']) != op['source'] for op in operations):
                raise RuntimeError('Production changed during reconciliation')
        finally:
            fresh.close()
        if args.apply:
            d.commit()
            verify()
        else:
            d.rollback()
        status = 'COMMITTED_AND_VERIFIED' if args.apply else 'REHEARSED_ROLLED_BACK'
        (folder / 'status.json').write_text(json.dumps({'status':status,'updates':len(operations)}))
        print(json.dumps({'status':status}), flush=True)
    finally:
        p.close()
        d.close()


if __name__ == '__main__':
    main()
