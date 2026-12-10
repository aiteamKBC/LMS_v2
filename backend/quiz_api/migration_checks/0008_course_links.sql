-- Includes malformed/orphan canonical rows even when no component references them.
SELECT l.id,l.quiz_id,l.free_course_id,l.free_course_week_id,
       array_remove(ARRAY[
         CASE WHEN q.id IS NULL THEN 'missing_quiz' END,
         CASE WHEN w.id IS NULL THEN 'missing_free_week' END,
         CASE WHEN fc.id IS NULL THEN 'missing_free_course' END,
         CASE WHEN w.course_id IS DISTINCT FROM l.free_course_id THEN 'week_course_conflict' END,
         CASE WHEN l.module_catalogue_id IS NOT NULL OR l.week_id IS NOT NULL THEN 'mixed_main_free_scope' END,
         CASE WHEN (SELECT count(*) FROM curriculum.quiz_course_links other
                    WHERE other.quiz_id=l.quiz_id AND (other.free_course_id IS NOT NULL OR other.free_course_week_id IS NOT NULL))>1
              THEN 'duplicate_free_scope' END,
         CASE WHEN coalesce(q.free_course_week_id,'')<>'' AND
                    (q.free_course_week_id IS DISTINCT FROM l.free_course_week_id OR coalesce(q.week_id,'')<>'')
              THEN 'origin_conflict' END,
         CASE WHEN NOT EXISTS (SELECT 1 FROM curriculum.free_programme_components c
                    WHERE c.free_module_id=l.free_course_week_id AND c.settings_json->>'linkedQuizId'=l.quiz_id::text)
              THEN 'no_matching_component' END
       ],NULL) AS issues
FROM curriculum.quiz_course_links l
LEFT JOIN curriculum.quizzes q ON q.id=l.quiz_id
LEFT JOIN curriculum.free_course_weeks w ON w.id=l.free_course_week_id
LEFT JOIN curriculum.free_courses fc ON fc.id=l.free_course_id
WHERE l.free_course_id IS NOT NULL OR l.free_course_week_id IS NOT NULL
ORDER BY l.id;
