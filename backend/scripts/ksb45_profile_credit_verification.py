"""Profile full-scope credit verification inside a rollback-only Dev transaction."""
import json
from pathlib import Path
import time

from ksb45_dev_correction import Correction,connect,require
from learner_api.ksb_domain import official_progress_relation,point_counts_sql

PACKAGE=Path(__file__).resolve().parents[1]/'.qa-tmp/ksb45-handoff'


def original_points_sql():
    """Retain the pre-fix verifier exactly for reproducible plan comparison."""
    return f'''WITH canonical AS MATERIALIZED (
        SELECT id,learner_id,accepted,free_course_ref,free_component_ref
        FROM "Learner".learner_progress_entries WHERE learner_id=ANY(%s) AND deleted_at IS NULL
    ), links AS (
        SELECT DISTINCT p.learner_id,p.id,k.ksb_code,p.accepted
        FROM canonical p JOIN {official_progress_relation(progress_relation='canonical')} k
          ON k.progress_id=p.id WHERE k.ksb_code IS NOT NULL
    ) SELECT learner_id,count(*) total,count(*) FILTER(WHERE accepted IS TRUE) achieved
        FROM links GROUP BY learner_id ORDER BY learner_id'''


def indexed_points_sql():
    return f'''WITH canonical AS MATERIALIZED (
        SELECT id,learner_id,accepted,free_course_ref,free_component_ref
        FROM "Learner".learner_progress_entries WHERE learner_id=ANY(%s) AND deleted_at IS NULL
    ), eligible AS MATERIALIZED (
        SELECT progress_id,ksb_code FROM {official_progress_relation(progress_relation='canonical')} k
        WHERE k.ksb_code IS NOT NULL
    ), links AS (
        SELECT DISTINCT p.learner_id,p.id,k.ksb_code,p.accepted
        FROM eligible k JOIN "Learner".learner_progress_entries p ON p.id=k.progress_id
    ) SELECT learner_id,count(*) total,count(*) FILTER(WHERE accepted IS TRUE) achieved
        FROM links GROUP BY learner_id ORDER BY learner_id'''


def main():
    c=Correction(PACKAGE)
    c.check_regressions()
    with connect() as db:
        db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ WRITE')
        db.execute("SET LOCAL lock_timeout='10s'")
        db.execute("SET LOCAL statement_timeout='60s'")
        c.lock_window(db)
        before=c.snapshot(db);c.check_baseline(before)
        try:
            c.apply(db)
            old=db.execute('EXPLAIN (FORMAT JSON) '+original_points_sql(),[c.ids]).fetchone()
            (PACKAGE/'credit-plan-original-after-rebind.private.json').write_text(json.dumps(old,default=str,indent=2))
            db.execute("SET LOCAL statement_timeout='15s'")
            started=time.monotonic()
            plan=db.execute('EXPLAIN (ANALYZE,BUFFERS,FORMAT JSON) '+indexed_points_sql(),[c.ids]).fetchone()
            (PACKAGE/'credit-plan-indexed-after-rebind.private.json').write_text(json.dumps(plan,default=str,indent=2))
            print('Indexed full-scope credit plan seconds',round(time.monotonic()-started,3),flush=True)
            expected={r['id']:(r['achieved'],r['total']) for r in before[0]}
            for attempt in range(3):
                start=time.monotonic()
                actual={r['learner_id']:(r['achieved'],r['total']) for r in db.execute(indexed_points_sql(),[c.ids])}
                require(actual==expected,'Indexed verification semantics differ')
                print('Full 45-learner credit comparison',attempt+1,'PASS',round(time.monotonic()-start,3),'seconds',flush=True)
            for owner in c.ids:
                counts=db.execute(point_counts_sql(),[owner]).fetchall()
                require((sum(r['pointsAchieved'] for r in counts),sum(r['evidenceCount'] for r in counts))==expected[owner],
                        'Actual single-learner canonical point reader differs')
            print('Actual canonical per-learner point reader: 45/45 unchanged',flush=True)
        finally:
            db.rollback()
    with connect() as db:
        db.execute("SET LOCAL statement_timeout='15s'")
        after=c.snapshot(db)
        require(after==before,'Profiling rollback changed the baseline')
        c.write_evidence('credit-profile-independent-rollback',after)
        print('Profiling rollback independently confirmed: 35 checks and 45 learners',flush=True)


if __name__=='__main__':
    main()
