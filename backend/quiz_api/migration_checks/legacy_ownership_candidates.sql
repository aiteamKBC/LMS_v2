-- PREPARED, NOT EXECUTED. Validate actual columns and original audit predicates
-- before generating exports; counts below must never be forced to supplied totals.
-- One row per Quiz. Candidate placements are evidence, NOT automatic reassignment.
SELECT q.id AS quiz_id,q.status,q.programme_id AS legacy_programme_id,q.week_id AS legacy_week_id,
 NOT EXISTS (SELECT 1 FROM curriculum.quiz_course_links l WHERE l.quiz_id=q.id
   AND l.module_catalogue_id IS NOT NULL AND l.free_course_id IS NULL AND l.free_course_week_id IS NULL)
   AND coalesce(q.programme_id,'')<>'' AS programme_owner_missing_link,
 NOT EXISTS (SELECT 1 FROM curriculum.quiz_course_links l WHERE l.quiz_id=q.id AND l.week_id=q.week_id
   AND l.module_catalogue_id IS NOT NULL AND l.free_course_id IS NULL AND l.free_course_week_id IS NULL)
   AND coalesce(q.week_id,'')<>'' AS week_mismatch,
 EXISTS (SELECT 1 FROM curriculum.quiz_course_links l
   JOIN curriculum.modules m ON m.module_catalogue_id=l.module_catalogue_id
   WHERE l.quiz_id=q.id AND l.free_course_id IS NULL AND l.free_course_week_id IS NULL
     AND q.programme_id IS DISTINCT FROM m.programme_id) AS programme_mismatch,
 (SELECT coalesce(jsonb_agg(jsonb_build_object('component_id',c.id,
      'module_id',c.module_catalogue_id,'module_programme_id',m.programme_id,
      'component_deleted_at',c.deleted_at,'module_deleted_at',m.deleted_at)),'[]'::jsonb)
  FROM curriculum.quiz_component_links l JOIN curriculum.components c ON c.id=l.component_id
  LEFT JOIN curriculum.modules m ON m.module_catalogue_id=c.module_catalogue_id
  WHERE l.quiz_id=q.id) AS main_component_evidence,
 (SELECT coalesce(jsonb_agg(jsonb_build_object('link_id',l.id,'module_id',l.module_catalogue_id,
      'week_id',l.week_id,'module_programme_id',m.programme_id)),'[]'::jsonb)
  FROM curriculum.quiz_course_links l LEFT JOIN curriculum.modules m ON m.module_catalogue_id=l.module_catalogue_id
  WHERE l.quiz_id=q.id AND l.free_course_id IS NULL AND l.free_course_week_id IS NULL) AS main_course_evidence,
 (SELECT coalesce(jsonb_agg(jsonb_build_object('week_id',w.id,'module_id',w.module_catalogue_id,
      'programme_id',m.programme_id,'deleted_at',w.deleted_at)),'[]'::jsonb)
  FROM curriculum.weeks w LEFT JOIN curriculum.modules m ON m.module_catalogue_id=w.module_catalogue_id
  WHERE w.id=q.week_id) AS legacy_week_evidence,
 (SELECT count(*) FROM "Learner".learner_progress_entries p WHERE p.quiz_ref=q.id::text) AS progress_record_count
FROM curriculum.quizzes q
WHERE coalesce(q.programme_id,'')<>'' OR coalesce(q.week_id,'')<>''
ORDER BY q.id;
