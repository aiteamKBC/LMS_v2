-- Run AFTER rehearsal/approved migration, with authoring writes paused.
-- PASS requires zero rows, not merely equal counts.
WITH expected AS (
 SELECT q.id AS quiz_id,c.id AS component_id,
        LEAST(c.deleted_at,w.deleted_at) AS unlinked_at
 FROM curriculum.free_programme_components c
 LEFT JOIN curriculum.free_course_weeks w ON w.id=c.free_module_id
 JOIN curriculum.quizzes q ON q.id::text=c.settings_json->>'linkedQuizId'
), actual AS (
 SELECT quiz_id,component_id,unlinked_at FROM curriculum.quiz_free_component_links
)
SELECT 'missing' AS issue,* FROM (SELECT * FROM expected EXCEPT SELECT * FROM actual) missing
UNION ALL
SELECT 'unexpected' AS issue,* FROM (SELECT * FROM actual EXCEPT SELECT * FROM expected) unexpected;
