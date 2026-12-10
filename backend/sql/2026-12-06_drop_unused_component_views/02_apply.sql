-- 02_apply.sql
-- Drops the three unused curriculum views. Run only after 01_preflight_readonly.sql
-- matched its expected results.
--
-- No CASCADE on purpose: if anything else has come to depend on a view since the
-- preflight, the DROP fails and the transaction rolls back, leaving all three in place.
-- No table, column or row is touched; KSB weights stay in
-- curriculum.ksb_component_mappings.

BEGIN;

SET LOCAL lock_timeout = '5s';

-- The two views built on component_learning_lineage go first.
DROP VIEW curriculum.component_ksb_weighting;
DROP VIEW curriculum.component_learning_summary;
DROP VIEW curriculum.component_learning_lineage;

COMMIT;
