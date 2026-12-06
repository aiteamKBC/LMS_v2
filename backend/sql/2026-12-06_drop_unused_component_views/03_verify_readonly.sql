-- 03_verify_readonly.sql
-- Read-only. Run after 02_apply.sql. Expected: remaining_views = 0.

SELECT count(*) AS remaining_views
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'curriculum'
  AND c.relname IN ('component_ksb_weighting', 'component_learning_lineage', 'component_learning_summary');
