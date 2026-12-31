"""Read-only attribution of the blocked chart revision using retained row provenance."""
import json
from pathlib import Path

from psycopg import sql
from ksb45_dev_correction import connect, require

PACKAGE=Path(__file__).resolve().parents[1]/'.qa-tmp/ksb45-handoff'


def main():
    owner=json.loads((PACKAGE/'chart-drift-owner.private.json').read_text())
    ident=owner['profile']['row']['id']
    evidence={'owner':owner,'source_rows':[],'tables_checked':[]}
    with connect() as db:
        db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        db.execute("SET LOCAL statement_timeout='15s'")
        revision=db.execute('SELECT learner_id,revision,xmin::text transaction_id FROM "Coach".chart_input_revision WHERE learner_id=%s',[ident]).fetchone()
        require(revision['revision']==int(owner['difference']['after']),'Chart revision changed again')
        evidence['revision']=revision
        tables=db.execute("""SELECT DISTINCT n.nspname,c.relname FROM pg_trigger t
            JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE NOT t.tgisinternal AND t.tgname LIKE 'coach_chart_event_%' ORDER BY 1,2""").fetchall()
        for table in tables:
            label=table['nspname']+'.'+table['relname']
            rows=db.execute(sql.SQL('SELECT to_jsonb(t) row,xmin::text transaction_id FROM {}.{} t WHERE xmin=%s::xid').format(
                sql.Identifier(table['nspname']),sql.Identifier(table['relname'])),[revision['transaction_id']]).fetchall()
            evidence['tables_checked'].append(label)
            evidence['source_rows'].extend({'table':label,**row} for row in rows)
            print(json.dumps({'table':label,'same_transaction_rows':len(rows)}),flush=True)
        evidence['observed_at']=str(db.execute('SELECT current_timestamp at').fetchone()['at'])
    (PACKAGE/'chart-revision-transaction-trace.private.json').write_text(json.dumps(evidence,default=str,indent=2))
    print(json.dumps({'tables_checked':len(tables),'matching_source_rows':len(evidence['source_rows'])}))


if __name__=='__main__':
    main()
