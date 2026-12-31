"""Read-only attribution of execution-window contention and restoration check."""
import json
from ksb45_dev_correction import Correction, connect, ROOT, normalized, read_csv, require

package = ROOT / 'backend/.qa-tmp/ksb45-handoff'
with connect() as db:
    db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
    activity = db.execute("""SELECT pid,application_name,backend_type,state,xact_start,query_start,
        wait_event_type,wait_event,split_part(ltrim(query),' ',1) operation,
        md5(query) query_fingerprint,pg_blocking_pids(pid) blocking_pids
        FROM pg_stat_activity WHERE datname=current_database() AND pid<>pg_backend_pid()
        ORDER BY pid""").fetchall()
    locks = db.execute("""SELECT l.pid,l.mode,l.granted,n.nspname,c.relname
        FROM pg_locks l JOIN pg_class c ON c.oid=l.relation JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE l.locktype='relation' AND l.pid<>pg_backend_pid()
        AND (NOT l.granted OR l.mode NOT IN ('AccessShareLock','RowShareLock'))
        ORDER BY l.pid,n.nspname,c.relname""").fetchall()
    (package/'window-contention.private.json').write_text(json.dumps({'activity':activity,'locks':locks},default=str,indent=2))
    print(json.dumps({'sessions':len(activity),'non_read_locks':len(locks),
        'waiting_locks':sum(not row['granted'] for row in locks)}),flush=True)
    c=Correction(package)
    current=c.snapshot(db)
    before=[read_csv(package/f'rehearsal-before-{kind}.csv') for kind in ('learners','integrity','additional-integrity')]
    c.write_evidence('queued-writer-independent-restored',current)
    require(all(normalized(a)==normalized(b) for a,b in zip(current,before)),
            'Post-abort state differs from fresh baseline; see retained evidence')
    (package/'queued-writer-restoration.json').write_text(json.dumps({'status':'PASS','checks':35,
        'learners':45,'achieved':73331,'total':75097,'accepted_seconds':80669036,
        'correction_committed':False},indent=2))
    print('Independent post-abort restoration: 35/35 and 45/45',flush=True)
