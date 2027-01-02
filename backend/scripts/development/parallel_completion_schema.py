"""Read-only compatibility inventory without learner payloads."""
import json
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/'.local/db04-e3-b-20261207'))
from inspect_source import connect
OUT=ROOT/'backend/.qa-tmp/parallel-completion-20270102'
with connect('production') as db:
    rows=db.execute('''SELECT table_schema,table_name,column_name,data_type FROM information_schema.columns
        WHERE (table_schema='Learner' AND table_name IN ('learner_progress_entries','free_course_hours_migration','learner_activity_sources'))
           OR (table_schema='curriculum' AND table_name IN ('free_programme_components','free_course_weeks','free_courses'))
           OR (table_schema IN ('Learner','curriculum') AND table_name LIKE '%%ksb%%')
        ORDER BY table_schema,table_name,ordinal_position''').fetchall()
    (OUT/'production-compatibility-schema.json').write_text(json.dumps(rows,indent=2))
    print(json.dumps({t:[r['column_name'] for r in rows if r['table_name']==t] for t in sorted({r['table_name'] for r in rows})}))
