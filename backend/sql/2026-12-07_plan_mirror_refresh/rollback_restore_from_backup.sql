-- ROLLBACK: undo the partial sync_learning_plans --apply run of 2026-12-08 on dev
-- (lms-ideal-architecture). Run the whole file top to bottom.
--
-- What happened: the sync was stopped after rewriting the legacy plan columns of
-- 111 learners in enrolment."Created_users". Nothing else was touched; the
-- canonical "Learner".learner_training_plan_modules table is unchanged.
-- The backup table was taken right before the run (536 rows).

-- 1) Before: how many learners differ from the backup. Expect 111.
SELECT count(*) AS changed_before
FROM enrolment."Created_users" c
JOIN enrolment.bak_created_users_plans_20261207 b ON b.id = c.id
WHERE c."Training_plan" IS DISTINCT FROM b."Training_plan"
   OR c."Learning_plan" IS DISTINCT FROM b."Learning_plan"
   OR c."Modules"       IS DISTINCT FROM b."Modules"
   OR c."Weeks"         IS DISTINCT FROM b."Weeks"
   OR c."Components"    IS DISTINCT FROM b."Components";

-- 2) Restore only the rows that differ (expect UPDATE 111).
UPDATE enrolment."Created_users" c
SET "Training_plan" = b."Training_plan", "Learning_plan" = b."Learning_plan",
    "Modules" = b."Modules", "Weeks" = b."Weeks", "Components" = b."Components"
FROM enrolment.bak_created_users_plans_20261207 b
WHERE b.id = c.id
  AND (c."Training_plan" IS DISTINCT FROM b."Training_plan"
    OR c."Learning_plan" IS DISTINCT FROM b."Learning_plan"
    OR c."Modules"       IS DISTINCT FROM b."Modules"
    OR c."Weeks"         IS DISTINCT FROM b."Weeks"
    OR c."Components"    IS DISTINCT FROM b."Components");

-- 3) After: expect 0.
SELECT count(*) AS changed_after
FROM enrolment."Created_users" c
JOIN enrolment.bak_created_users_plans_20261207 b ON b.id = c.id
WHERE c."Training_plan" IS DISTINCT FROM b."Training_plan"
   OR c."Learning_plan" IS DISTINCT FROM b."Learning_plan"
   OR c."Modules"       IS DISTINCT FROM b."Modules"
   OR c."Weeks"         IS DISTINCT FROM b."Weeks"
   OR c."Components"    IS DISTINCT FROM b."Components";

-- 4) Only once step 3 returned 0: remove the backup table.
DROP TABLE enrolment.bak_created_users_plans_20261207;
