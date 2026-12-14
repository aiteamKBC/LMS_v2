"""Render guarded Dev-only SQL from a private verified bundle. Never connects to a DB.

Default output ends with ROLLBACK. This program has no execution/commit mode.
"""
import argparse
import json
from pathlib import Path

DEV_BRANCH = 'br-raspy-sky-abvs8lq9'


def literal(value):
    return "'" + str(value).replace("'", "''") + "'"


def json_literal(value):
    return literal(json.dumps(value, ensure_ascii=False)) + '::jsonb'


def render(bundle, *, isolated_test=False):
    catalogue, links, attempts = bundle['catalogue'], bundle['links'], bundle['attempts']
    assert len(catalogue)==12 and len(links)==18 and len(attempts)==5
    assert len({r['id'] for r in catalogue})==12 and len({r['id'] for r in attempts})==5
    target = ("current_database()='free_course_certificate_tests' AND current_setting('neon.branch_id',true) IS NULL"
              if isolated_test else "current_database()='neondb' AND current_setting('neon.branch_id',true)="+literal(DEV_BRANCH))
    sql = ["-- Proposal only. Existing triggers remain enabled; review their effects before execution.",
           "-- ROLLBACK does not restore sequence allocations made by any existing triggers.",
           "BEGIN; SET TRANSACTION ISOLATION LEVEL REPEATABLE READ;",
           "SET LOCAL TIME ZONE 'UTC'; SET LOCAL standard_conforming_strings=on; SET LOCAL lock_timeout='5s'; SET LOCAL statement_timeout='300s';",
           "DO $guard$ BEGIN IF ("+target+") IS NOT TRUE THEN RAISE EXCEPTION 'Wrong database target'; END IF; END $guard$;",
           "LOCK TABLE \"Learner\".subject_activity_attempts,curriculum.historical_components,\"Learner\".learner_free_course_historical_activities IN SHARE ROW EXCLUSIVE MODE;",
           "CREATE TEMP TABLE expected_catalogue (LIKE curriculum.historical_components) ON COMMIT DROP;",
           "CREATE TEMP TABLE expected_attempts (LIKE \"Learner\".subject_activity_attempts) ON COMMIT DROP;",
           "CREATE TEMP TABLE expected_links (LIKE \"Learner\".learner_free_course_historical_activities) ON COMMIT DROP;"]
    for name,table,rows in [('catalogue','curriculum.historical_components',catalogue),('attempts','\"Learner\".subject_activity_attempts',attempts),('links','\"Learner\".learner_free_course_historical_activities',links)]:
        sql.append('INSERT INTO expected_'+name+' SELECT * FROM jsonb_populate_recordset(NULL::'+table+','+json_literal(rows)+');')
    checks=[]
    for trigger in bundle.get('attempt_triggers', []):
        checks.append("IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgrelid='\"Learner\".subject_activity_attempts'::regclass AND tgname=" + literal(trigger['tgname']) +
                      " AND pg_get_triggerdef(oid)=" + literal(trigger['definition']) + " AND pg_get_functiondef(tgfoid)=" + literal(trigger['function']) +
                      " AND tgenabled='O') THEN RAISE EXCEPTION 'Original attempt trigger drift'; END IF;")
    for table,expected in bundle['baseline'].items():
        # Relation names are produced by the local verifier, never request data.
        if not (table.startswith('\"Learner\".') or table.startswith('curriculum.')) or not table.replace('\"','').replace('.','').replace('_','').isalnum():
            raise ValueError('Invalid protected relation')
        sql.append('LOCK TABLE '+table+' IN SHARE MODE;')
        expression="to_jsonb(t)-'historical_component_ref'" if table.endswith('subject_activity_attempts') else 'to_jsonb(t)'
        where = ''
        if table.endswith('subject_activity_attempts'):where=' WHERE NOT EXISTS (SELECT 1 FROM expected_attempts e WHERE e.id=t.id)'
        if table=='curriculum.historical_components':where=' WHERE NOT EXISTS (SELECT 1 FROM expected_catalogue e WHERE e.id=t.id)'
        digest="md5(string_agg(md5(("+expression+")::text),',' ORDER BY md5(("+expression+")::text)))"
        checks.append("IF (SELECT jsonb_build_object('count',count(*),'hash',"+digest+") FROM "+table+' t'+where+") IS DISTINCT FROM "+json_literal(expected)+" THEN RAISE EXCEPTION 'Protected baseline drift: "+table.replace("'","''")+"'; END IF;")
    checks.append('''IF EXISTS (SELECT 1 FROM expected_links x JOIN "Learner".learner_free_course_historical_activities l
      ON l.assignment_id=x.assignment_id AND l.historical_component_ref=x.historical_component_ref
      WHERE to_jsonb(l) IS DISTINCT FROM to_jsonb(x)) THEN RAISE EXCEPTION 'Existing review link conflict'; END IF;''')
    checks.append('''IF EXISTS (SELECT 1 FROM "Learner".learner_free_course_historical_activities l
      WHERE NOT EXISTS (SELECT 1 FROM expected_links x WHERE x.assignment_id=l.assignment_id AND x.historical_component_ref=l.historical_component_ref))
      THEN RAISE EXCEPTION 'Unexpected historical review scope'; END IF;''')
    for name,table in [('catalogue','curriculum.historical_components'),('attempts','\"Learner\".subject_activity_attempts')]:
        checks.append('IF EXISTS (SELECT 1 FROM expected_'+name+' e JOIN '+table+" t ON t.id=e.id WHERE to_jsonb(t) IS DISTINCT FROM to_jsonb(e)) THEN RAISE EXCEPTION 'Existing "+name+" identity conflict'; END IF;")
    for owner in bundle['owners']:
        checks.append('IF NOT EXISTS (SELECT 1 FROM "Learner".learner_free_courses e JOIN "Learner".learners l ON l.id=e.learner_id WHERE e.id='+str(int(owner['id']))+' AND e.learner_id='+str(int(owner['learner_id']))+' AND e.free_course_ref='+literal(owner['free_course_ref'])+' AND l.uuid::text='+literal(owner['uuid'])+") THEN RAISE EXCEPTION 'Assignment or canonical owner drift'; END IF;")
    checks.append('''IF EXISTS (SELECT 1 FROM expected_links x JOIN "Learner".learner_free_courses e ON e.id=x.assignment_id
      LEFT JOIN curriculum.free_programme_components a ON a.id=x.existing_free_component_ref
      LEFT JOIN curriculum.free_course_weeks w ON w.id=a.free_module_id
      WHERE x.existing_free_component_ref IS NOT NULL AND (a.id IS NULL OR a.deleted_at IS NULL OR w.course_id IS DISTINCT FROM e.free_course_ref))
      THEN RAISE EXCEPTION 'Archived reuse identity drift'; END IF;''')
    guard='DO $check$ BEGIN\n'+'\n'.join(checks)+'\nEND $check$;'
    sql.append(guard)
    sql += ['INSERT INTO curriculum.historical_components SELECT e.* FROM expected_catalogue e WHERE NOT EXISTS (SELECT 1 FROM curriculum.historical_components t WHERE t.id=e.id);',
            'INSERT INTO "Learner".learner_free_course_historical_activities SELECT e.* FROM expected_links e WHERE NOT EXISTS (SELECT 1 FROM "Learner".learner_free_course_historical_activities t WHERE t.assignment_id=e.assignment_id AND t.historical_component_ref=e.historical_component_ref);',
            "SET LOCAL lms.historical_recovery='verified-original-attempts';",
            'INSERT INTO "Learner".subject_activity_attempts SELECT e.* FROM expected_attempts e WHERE NOT EXISTS (SELECT 1 FROM "Learner".subject_activity_attempts t WHERE t.id=e.id);',guard]
    sql.append('''DO $after$ BEGIN
      IF (SELECT count(*) FROM curriculum.historical_components t JOIN expected_catalogue e USING(id))<>12
       OR (SELECT count(*) FROM "Learner".subject_activity_attempts t JOIN expected_attempts e USING(id))<>5
       OR (SELECT count(*) FROM "Learner".learner_free_course_historical_activities)<>18
       THEN RAISE EXCEPTION 'Incomplete recovery'; END IF;
      END $after$;''')
    for expected in bundle.get('expected_progress', []):
        owner_id=int(expected['learner_id']); course=literal(expected['course_id'])
        projection = ('''WITH visible AS (
          SELECT EXISTS (SELECT 1 FROM "Learner".learner_free_course_progress p
            WHERE p.learner_id=OWNER AND p.component_ref=a.id AND p.free_course_ref=COURSE
            AND p.status='active' AND p.deleted_at IS NULL AND p.is_completed) completed
          FROM curriculum.free_programme_components a JOIN curriculum.free_course_weeks w ON w.id=a.free_module_id
          WHERE w.course_id=COURSE AND w.deleted_at IS NULL AND w.status='active' AND a.deleted_at IS NULL
          AND NOT EXISTS (SELECT 1 FROM "Learner".learner_free_course_historical_activities h
            JOIN "Learner".learner_free_courses e ON e.id=h.assignment_id
            WHERE e.learner_id=OWNER AND h.existing_free_component_ref=a.id)
          UNION ALL
          SELECT EXISTS (SELECT 1 FROM "Learner".subject_activity_attempts a WHERE a.learner_id=OWNER
            AND a.kind='quiz' AND a.completed AND a.passed AND a.submitted_at IS NOT NULL
            AND (a.historical_component_ref=h.historical_component_ref OR a.free_component_ref=h.existing_free_component_ref))
          FROM "Learner".learner_free_course_historical_activities h JOIN "Learner".learner_free_courses e ON e.id=h.assignment_id
          WHERE e.learner_id=OWNER AND e.free_course_ref=COURSE)
          SELECT jsonb_build_object('total',count(*),'completed',count(*) FILTER (WHERE completed)) FROM visible'''
          .replace('OWNER',str(owner_id)).replace('COURSE',course))
        sql.append("DO $parity$ BEGIN IF ("+projection+") IS DISTINCT FROM "+json_literal({'total':expected['total'],'completed':expected['completed']})+" THEN RAISE EXCEPTION 'Displayed progress mismatch'; END IF; END $parity$;")
        sql.append(projection+';')
    sql.append('''SELECT e.learner_id,e.free_course_ref,count(*) historical_activities,
      count(*) FILTER (WHERE EXISTS(SELECT 1 FROM "Learner".subject_activity_attempts a
       WHERE a.learner_id=e.learner_id AND a.kind='quiz' AND a.completed AND a.passed AND a.submitted_at IS NOT NULL
       AND (a.historical_component_ref=h.historical_component_ref OR a.free_component_ref=h.existing_free_component_ref))) historical_completed
      FROM "Learner".learner_free_course_historical_activities h
      JOIN "Learner".learner_free_courses e ON e.id=h.assignment_id
      GROUP BY e.learner_id,e.free_course_ref ORDER BY e.learner_id,e.free_course_ref;
      SELECT count(*) total,count(*) FILTER (WHERE status='active' AND deleted_at IS NULL AND is_completed) completed,
       count(*) FILTER (WHERE status='active' AND deleted_at IS NULL AND NOT is_completed) incomplete,
       count(*) FILTER (WHERE status<>'active' OR deleted_at IS NOT NULL) historical
       FROM "Learner".learner_free_course_progress;
      ROLLBACK;''')
    return '\n'.join(sql)+'\n'


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bundle',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    args.output.write_text(render(json.loads(args.bundle.read_text(encoding='utf-8'))),encoding='utf-8')
