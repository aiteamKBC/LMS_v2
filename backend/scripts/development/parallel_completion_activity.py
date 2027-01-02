"""Read-only query latency inventory; no query text or parameters are emitted."""
import json
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/'.local/db04-e3-b-20261207'))
from inspect_source import connect
for environment in ('development','production'):
    with connect(environment) as db:
        rows=db.execute('''SELECT state,wait_event_type,wait_event,
            extract(epoch FROM clock_timestamp()-query_start)::int age_seconds,
            left(ltrim(query),6) command,md5(query) query_fingerprint
            FROM pg_stat_activity WHERE datname=current_database() AND state='active'
            ORDER BY query_start''').fetchall()
        print(json.dumps(dict(environment=environment,active=rows),default=str))
