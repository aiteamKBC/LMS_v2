"""Account for separately committed repairs without performing any writes."""
import argparse
from collections import Counter
from decimal import Decimal
from pathlib import Path
import json
import re
from final_reconciliation_guard import connect, read, save, require
from restore_production_plan_coverage import secure_folder


def seconds(row):
    return Decimal(str(row.get('actual_seconds') or 0)) if row.get('accepted') and not row.get('deleted_at') else Decimal(0)


def main():
    ap = argparse.ArgumentParser(); ap.add_argument('baseline', type=Path); args = ap.parse_args()
    root = args.baseline.parent; folder = secure_folder('final-learning-external-changes')
    batches = []; actions = []; first = {}; latest = {}; source = {}; chain_drift = []
    for path in sorted(root.iterdir()):
        stamp = re.search(r'20261227T(\d{6})', path.name)
        if not path.is_dir() or not path.name.startswith('my-progress-') or not stamp or stamp.group(1) < '095803':
            continue
        if not (path / 'receipt.json').exists(): continue
        receipt = read(path / 'receipt.json')
        if not receipt.get('applied'): continue
        batches.append({'folder': str(path), 'receipt': receipt})
    batches.sort(key=lambda b: re.search(r'20261227T\d+', b['folder']).group())
    closure_batches = []
    for batch in batches:
        path = Path(batch['folder'])
        require(batch['receipt'].get('independently_verified'), 'External receipt lacks verification')
        if 'month-closure' in path.name:
            closure_batches.append(path); continue
        before = read(path / 'preimages.private.json'); validated = read(path / 'validated.private.json')
        if 'reflection-hour-aliases' in path.name:
            require(isinstance(before, dict) and set(before) == {'proof', 'graphs'}, 'Unexpected reflection-alias receipt')
            pairs = before['proof']; graphs = before['graphs']; before = []
            for original, development in pairs:
                from reconcile_my_progress_reflection_hours import admissible
                require(admissible(original, development), 'Alias provenance not independently admissible')
                pid = development['generated'][0]['id']
                before.append({'production': {'progress': original['native']}, 'development': graphs[str(pid)]})
                source[original['native']['id']] = original['native']
            after = validated
        else:
            after = validated['after']
        for item in before:
            old = item['development']['progress']; new = after[str(old['id'])]['progress']; pid = old['id']
            if pid in latest and latest[pid] != old: chain_drift.append({'progress_id':pid, 'batch':str(path)})
            first.setdefault(pid, old); latest[pid] = new
            p = item['production']['progress']; source[p['id']] = p
            actions.append({'batch':str(path), 'learner_uuid':item['development']['uuid'], 'progress_id':pid,
                'source_progress_id':p['id'], 'fields':sorted(k for k in old.keys() | new.keys() if old.get(k) != new.get(k)),
                'before':old, 'after':new, 'accepted_seconds_delta':str(seconds(new)-seconds(old))})
    p, d = connect('production'), connect('development')
    try:
        current = {r['r']['id']:r['r'] for r in d.execute('SELECT to_jsonb(p) r FROM "Learner".learner_progress_entries p WHERE id=ANY(%s)', [list(latest)])}
        source_now = {r['r']['id']:r['r'] for r in p.execute('SELECT to_jsonb(p) r FROM "Learner".learner_progress_entries p WHERE id=ANY(%s)', [list(source)])}
        mismatched = [pid for pid, r in latest.items() if current.get(pid) != r]
        source_drift = [pid for pid, r in source.items() if source_now.get(pid) != r]
        closures = []
        for path in closure_batches:
            validated = read(path / 'validated.private.json')
            state = validated['after']
            for category, table in [('targets', 'learner_monthly_targets'), ('signatures', 'learner_monthly_signatures')]:
                from psycopg import sql
                values = state[category]
                if isinstance(values, list): expected = {r['id']:r for r in values}
                else: expected = {r['id']:r for r in values.values()}
                actual = {r['r']['id']:r['r'] for r in d.execute(sql.SQL('SELECT to_jsonb(t) r FROM {} t WHERE id=ANY(%s)').format(sql.Identifier('Learner', table)), [list(expected)])}
                ignored = {'actual_seconds_total', 'actual_updated_at', 'actual_summary'} if category == 'targets' else set()
                strip = lambda r: {k:v for k,v in (r or {}).items() if k not in ignored}
                closures.append({'batch':str(path), 'table':table, 'verified_rows':len(expected),
                                 'derived_cache_differences':sum(actual.get(i) != r and strip(actual.get(i)) == strip(r) for i,r in expected.items()),
                                 'differences':[i for i,r in expected.items() if strip(actual.get(i)) != strip(r)]})
    finally:
        p.close(); d.close()
    summary = {'external_batches':len(batches), 'progress_update_operations':len(actions), 'distinct_progress_rows':len(latest),
        'progress_source_rows':len(source), 'accepted_seconds_net_delta':str(sum((seconds(latest[k])-seconds(first[k]) for k in latest), Decimal(0))),
        'field_patterns':dict(Counter(','.join(r['fields']) for r in actions)), 'chain_drift':len(chain_drift),
        'development_postimage_drift':len(mismatched), 'production_source_drift':len(source_drift),
        'closure_checks':[{**r,'differences':len(r['differences'])} for r in closures], 'database_writes':False}
    save(folder, 'batches.private.json', batches); save(folder, 'progress-actions.private.json', actions)
    save(folder, 'verification.private.json', {'chain':chain_drift,'development':mismatched,'production':source_drift,'closures':closures})
    save(folder, 'summary.json', summary)
    print(json.dumps({'folder':str(folder), **summary}), flush=True)


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(json.dumps({'status':'BLOCKED','error':type(error).__name__, 'guard':str(error) if isinstance(error,RuntimeError) else None,
                          'sqlstate':getattr(error,'sqlstate',None)}), flush=True)
        raise SystemExit(1)
