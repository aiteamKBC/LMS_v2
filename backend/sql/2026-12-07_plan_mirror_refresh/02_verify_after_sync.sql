-- Step 3 of 3. Run after the sync. Read-only.
-- Expect new_only = 0 and legacy_only = 0 (one learner without a
-- "Learner".learners row is skipped by the sync and is excluded here).
WITH prof AS (SELECT id pid, enrolment_id eid FROM "Learner".learners WHERE enrolment_id IS NOT NULL),
cu AS (SELECT id eid,
         CASE WHEN jsonb_typeof("Training_plan")='array' AND jsonb_array_length("Training_plan")>0 THEN "Training_plan"
              WHEN jsonb_typeof("Learning_plan")='array' THEN "Learning_plan" ELSE '[]'::jsonb END plan
       FROM enrolment."Created_users" WHERE id IN (SELECT eid FROM prof)),
legacy AS (SELECT DISTINCT cu.eid, e->>'moduleId' mid FROM cu, jsonb_array_elements(cu.plan) e WHERE e->>'moduleId' IS NOT NULL),
neu AS (SELECT DISTINCT p.eid, t.curriculum_module_id mid FROM "Learner".learner_training_plan_modules t JOIN prof p ON p.pid=t.learner_id)
SELECT
  (SELECT count(*) FROM neu n WHERE NOT EXISTS (SELECT 1 FROM legacy l WHERE l.eid=n.eid AND l.mid=n.mid)) AS new_only,
  (SELECT count(*) FROM legacy l WHERE NOT EXISTS (SELECT 1 FROM neu n WHERE n.eid=l.eid AND n.mid=l.mid)) AS legacy_only;
