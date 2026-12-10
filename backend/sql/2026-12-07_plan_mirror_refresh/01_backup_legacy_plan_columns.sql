-- Step 1 of 3. Run on dev (lms-ideal-architecture) BEFORE
--   python manage.py sync_learning_plans --apply
-- Keeps a copy of the legacy plan columns the sync rewrites, so any learner
-- can be put back. Writes nothing to Created_users itself.
CREATE TABLE enrolment.bak_created_users_plans_20261207 AS
SELECT id, "Training_plan", "Learning_plan", "Modules", "Weeks", "Components", now() AS backed_up_at
FROM enrolment."Created_users";

-- Expect bak_rows = live_rows (536 on 2026-12-07).
SELECT (SELECT count(*) FROM enrolment.bak_created_users_plans_20261207) AS bak_rows,
       (SELECT count(*) FROM enrolment."Created_users") AS live_rows;
