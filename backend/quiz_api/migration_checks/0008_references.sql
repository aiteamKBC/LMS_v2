-- SELECT only. Execute only after schema preflight and explicit target approval.
-- No casts of untrusted linkedQuizId values; exact matching mirrors 0008.
WITH refs AS (
 SELECT c.id AS component_id, c.free_module_id, c.type, c.deleted_at,
        jsonb_typeof(c.settings_json) AS settings_type,
        c.settings_json ? 'linkedQuizId' AS has_reference,
        jsonb_typeof(c.settings_json->'linkedQuizId') AS reference_type,
        c.settings_json->>'linkedQuizId' AS raw_reference,
        w.id AS resolved_week, w.course_id, w.deleted_at AS week_deleted_at,
        fc.id AS resolved_course, q.id AS quiz_id,
        q.free_course_week_id AS origin_free_week, q.week_id AS origin_main_week,
        q.status AS quiz_status,
        LEAST(c.deleted_at,w.deleted_at) AS expected_unlinked_at,
        CASE WHEN c.deleted_at IS NOT NULL OR w.deleted_at IS NOT NULL
             THEN 'historical' ELSE 'active' END AS expected_placement_state,
        (SELECT count(*) FROM curriculum.quiz_component_links l
         WHERE l.quiz_id=q.id AND l.component_id=c.id) AS existing_legacy_link_count
 FROM curriculum.free_programme_components c
 LEFT JOIN curriculum.free_course_weeks w ON w.id=c.free_module_id
 LEFT JOIN curriculum.free_courses fc ON fc.id=w.course_id
 LEFT JOIN curriculum.quizzes q ON q.id::text=c.settings_json->>'linkedQuizId'
), classified AS (
 SELECT r.*, array_remove(ARRAY[
   CASE WHEN settings_type IS DISTINCT FROM 'object' THEN 'invalid_settings_object' END,
   CASE WHEN has_reference AND reference_type='null' THEN 'null_reference' END,
   CASE WHEN has_reference AND reference_type NOT IN ('string','number','null') THEN 'invalid_reference_type' END,
   CASE WHEN has_reference AND raw_reference='' THEN 'empty_reference' END,
   CASE WHEN raw_reference IS NOT NULL AND raw_reference !~ '^[1-9][0-9]*$' THEN 'noncanonical_id' END,
   CASE WHEN raw_reference IS NOT NULL AND quiz_id IS NULL THEN 'unmatched_reference' END,
   CASE WHEN has_reference AND resolved_week IS NULL THEN 'missing_week' END,
   CASE WHEN has_reference AND resolved_course IS NULL THEN 'missing_course' END,
   CASE WHEN has_reference AND (type IS NULL OR lower(type) NOT LIKE '%quiz%') THEN 'non_quiz_component' END,
   CASE WHEN has_reference AND (deleted_at IS NOT NULL OR week_deleted_at IS NOT NULL) THEN 'deleted_placement' END,
   CASE WHEN quiz_id IS NOT NULL AND coalesce(origin_free_week,'')<>''
     AND (origin_free_week IS DISTINCT FROM free_module_id OR coalesce(origin_main_week,'')<>'') THEN 'origin_conflict' END,
   CASE WHEN quiz_id IS NOT NULL AND EXISTS (
     SELECT 1 FROM refs other WHERE other.quiz_id=r.quiz_id
       AND (other.free_module_id IS DISTINCT FROM r.free_module_id OR other.course_id IS DISTINCT FROM r.course_id)
   ) THEN 'multiple_free_scopes' END,
   CASE WHEN quiz_id IS NOT NULL AND (SELECT count(*) FROM curriculum.quiz_course_links l
     WHERE l.quiz_id=r.quiz_id AND (l.free_course_id IS NOT NULL OR l.free_course_week_id IS NOT NULL))<>1
     THEN 'missing_or_duplicate_canonical_link' END,
   CASE WHEN quiz_id IS NOT NULL AND EXISTS (SELECT 1 FROM curriculum.quiz_course_links l
     WHERE l.quiz_id=r.quiz_id AND (l.free_course_id IS NOT NULL OR l.free_course_week_id IS NOT NULL)
       AND (l.free_course_id IS DISTINCT FROM r.course_id OR l.free_course_week_id IS DISTINCT FROM r.free_module_id
            OR l.module_catalogue_id IS NOT NULL OR l.week_id IS NOT NULL)) THEN 'canonical_scope_conflict' END
 ], NULL) AS issues FROM refs r
)
SELECT * FROM classified ORDER BY component_id;
