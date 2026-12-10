-- 01_preflight_readonly.sql
-- Read-only. Run on the target database BEFORE 02_apply.sql and check every result.
--
-- Expected on dev (lms-ideal-architecture), captured 2026-12-06:
--   Query 1: three rows, owner neondb_owner, no ACL, no comment, and these md5 values:
--     component_ksb_weighting      1d9da99fcf6fb21c57274b799b45975c
--     component_learning_lineage   f17adb920d7c02160ce1d3122cdb1996
--     component_learning_summary   5cebca00ac5015c83a9b0ccccdce24bd
--   If an md5 differs, the view was changed after rollback/rollback.sql was written:
--   stop and refresh the rollback before dropping.
--   Query 2: only the two views that sit on component_learning_lineage
--     (component_ksb_weighting, component_learning_summary). Anything else: stop.
--   Query 3: no rows. Any function that names a view: stop.
--   Query 4: calls_on_views = 0 (or only manual console reads), and note stats_since.

-- 1. The three views, their owner, grants, comment and definition fingerprint.
SELECT c.relname,
       pg_get_userbyid(c.relowner)           AS owner,
       c.relacl::text                        AS acl,
       obj_description(c.oid, 'pg_class')    AS comment,
       md5(pg_get_viewdef(c.oid, true))      AS def_md5
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'curriculum'
  AND c.relname IN ('component_ksb_weighting', 'component_learning_lineage', 'component_learning_summary')
ORDER BY c.relname;

-- 2. Every database object that depends on one of the three views.
SELECT DISTINCT src.relname                        AS view_name,
       dep_ns.nspname || '.' || dep.relname        AS depends_on_it,
       dep.relkind
FROM pg_depend d
JOIN pg_rewrite r          ON r.oid = d.objid
JOIN pg_class dep          ON dep.oid = r.ev_class
JOIN pg_namespace dep_ns   ON dep_ns.oid = dep.relnamespace
JOIN pg_class src          ON src.oid = d.refobjid
JOIN pg_namespace sn       ON sn.oid = src.relnamespace
WHERE sn.nspname = 'curriculum'
  AND src.relname IN ('component_ksb_weighting', 'component_learning_lineage', 'component_learning_summary')
  AND dep.oid <> src.oid
ORDER BY 1, 2;

-- 3. Functions whose body names one of the views.
SELECT n.nspname || '.' || p.proname AS function_name
FROM pg_proc p
JOIN pg_namespace n ON n.oid = p.pronamespace
WHERE n.nspname NOT IN ('pg_catalog', 'information_schema')
  AND p.prosrc ~ '(component_ksb_weighting|component_learning_lineage|component_learning_summary)';

-- 4. Recorded use since the statistics were last reset.
SELECT (SELECT stats_reset FROM pg_stat_statements_info) AS stats_since,
       coalesce(sum(s.calls), 0)                         AS calls_on_views
FROM pg_stat_statements s
WHERE s.query ~* '(component_ksb_weighting|component_learning_lineage|component_learning_summary)';
