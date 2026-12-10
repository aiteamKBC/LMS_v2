-- PREPARED ONLY. This is an exact-text numeric predicate; do not normalize IDs.
-- Confirm the original audit's predicate before claiming the reported 135 rows.
-- Preserve every raw reference and progress row; no learner identity in output.
SELECT p.id AS progress_id,p.quiz_ref,p.kind,p.programme_ref,p.module_ref,
       p.week_ref,p.component_ref,p.free_course_ref,p.free_component_ref
FROM "Learner".learner_progress_entries p
WHERE p.quiz_ref ~ '^[0-9]+$'
AND NOT EXISTS (SELECT 1 FROM curriculum.quizzes q WHERE q.id::text=p.quiz_ref)
ORDER BY p.id;
