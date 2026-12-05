/*
LA-06 reconciliation batch 2: remaining proven recorder adoptions.

Default mode is REHEARSAL: the final transaction control statement is ROLLBACK.
After a successful rehearsal and owner review, change only that ROLLBACK to
COMMIT and execute the complete script again in the Neon Dev SQL Editor.

This batch changes only public.django_migrations. It adopts 18 migrations whose
physical/state/graph outcomes are already present and verified. Migration 0042
is deliberately excluded: its forward RunPython must execute immediately after
Batch 2, before application writers or refresh workers resume.
*/

BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '90s';
SET LOCAL idle_in_transaction_session_timeout = '5min';
SET LOCAL application_name = 'LA-06 batch 2 rehearsal';

DO $environment_guard$
BEGIN
    IF current_database() IS DISTINCT FROM 'neondb'
       OR current_setting('neon.branch_id', true)
            IS DISTINCT FROM 'br-raspy-sky-abvs8lq9'
    THEN
        RAISE EXCEPTION USING
            MESSAGE = 'LA-06 batch 2 is restricted to neondb on br-raspy-sky-abvs8lq9',
            ERRCODE = '55000';
    END IF;
    IF current_setting('transaction_read_only') <> 'off' THEN
        RAISE EXCEPTION USING
            MESSAGE = 'LA-06 batch 2 requires the writable Neon Dev branch; Production must remain read-only',
            ERRCODE = '25006';
    END IF;
    IF to_regclass('public.django_migrations') IS NULL THEN
        RAISE EXCEPTION 'public.django_migrations is missing';
    END IF;
END
$environment_guard$;

SELECT pg_advisory_xact_lock(hashtextextended('LMS_v2:LA-06:br-raspy-sky-abvs8lq9', 0));
LOCK TABLE public.django_migrations IN SHARE ROW EXCLUSIVE MODE;

DO $preconditions$
DECLARE
    missing_batch_1 text;
    unexpected_recorded text;
BEGIN
    /* Exact Batch 1 identity check: 11 Curriculum + 2 Learner. */
    SELECT string_agg(format('%s.%s', b.app, b.name), ', ' ORDER BY b.app, b.name)
      INTO missing_batch_1
      FROM (VALUES
          ('curriculum_api', '0085_drop_modules_weeks_number'),
          ('curriculum_api', '0088_module_schedule_mode'),
          ('curriculum_api', '0089_free_course_content_soft_delete'),
          ('curriculum_api', '0089_module_week_starts_on'),
          ('curriculum_api', '0090_delivery_calendars'),
          ('curriculum_api', '0090_free_course_video_changes'),
          ('curriculum_api', '0091_curriculum_video_source'),
          ('curriculum_api', '0091_module_week_boundary_mode'),
          ('curriculum_api', '0092_england_only_holiday_calendars'),
          ('curriculum_api', '0093_official_england_holidays_only'),
          ('curriculum_api', '0098_merge_reconciled_curriculum_heads'),
          ('learner_api', '0029_monthly_actual_summary_storage'),
          ('learner_api', '0031_placementcoach_placementcohort_placementgroup_and_more')
      ) AS b(app, name)
     WHERE NOT EXISTS (
         SELECT 1 FROM public.django_migrations d
          WHERE d.app = b.app AND d.name = b.name
     );
    IF missing_batch_1 IS NOT NULL THEN
        RAISE EXCEPTION 'Batch 1 recorder prerequisite is incomplete: %', missing_batch_1;
    END IF;
    IF (SELECT count(*) FROM public.django_migrations d
         WHERE (d.app, d.name) IN (
          ('curriculum_api', '0085_drop_modules_weeks_number'),
          ('curriculum_api', '0088_module_schedule_mode'),
          ('curriculum_api', '0089_free_course_content_soft_delete'),
          ('curriculum_api', '0089_module_week_starts_on'),
          ('curriculum_api', '0090_delivery_calendars'),
          ('curriculum_api', '0090_free_course_video_changes'),
          ('curriculum_api', '0091_curriculum_video_source'),
          ('curriculum_api', '0091_module_week_boundary_mode'),
          ('curriculum_api', '0092_england_only_holiday_calendars'),
          ('curriculum_api', '0093_official_england_holidays_only'),
          ('curriculum_api', '0098_merge_reconciled_curriculum_heads'),
          ('learner_api', '0029_monthly_actual_summary_storage'),
          ('learner_api', '0031_placementcoach_placementcohort_placementgroup_and_more')
         )) <> 13 THEN
        RAISE EXCEPTION 'Expected exactly 13 Batch 1 recorder rows';
    END IF;

    /* No Batch 2 row or 0042 may already be recorded. */
    SELECT string_agg(format('%s.%s', c.app, c.name), ', ' ORDER BY c.app, c.name)
      INTO unexpected_recorded
      FROM (VALUES
          ('learner_api', '0030_monthly_actual_summary_events'),
          ('learner_api', '0031_attendance_monthly_target_link'),
          ('learner_api', '0032_subject_attempt_monthly_target_link'),
          ('learner_api', '0033_source_lms_actual_hours_links'),
          ('learner_api', '0034_assignment_monthly_target_link'),
          ('learner_api', '0035_source_lms_actual_hours_profile'),
          ('learner_api', '0036_legacy_hours_current_learner_identity'),
          ('learner_api', '0037_activity_revision_owner_integrity'),
          ('learner_api', '0038_reflection_progress_link'),
          ('learner_api', '0039_progress_update_revisions'),
          ('learner_api', '0032_canonical_ksb_state'),
          ('learner_api', '0033_canonical_free_course_ledger_identity'),
          ('curriculum_api', '0099_canonical_ksb_state'),
          ('curriculum_api', '0100_normalized_tutor_notifications'),
          ('curriculum_api', '0101_module_hours_workflows'),
          ('curriculum_api', '0102_merge_retained_country_calendars'),
          ('learner_api', '0040_merge_learner_branches'),
          ('learner_api', '0041_la06b_model_state'),
          ('learner_api', '0042_canonical_monthly_actual_invalidation')
      ) AS c(app, name)
      JOIN public.django_migrations d USING (app, name);
    IF unexpected_recorded IS NOT NULL THEN
        RAISE EXCEPTION 'Batch 2 starting state changed; already recorded: %', unexpected_recorded;
    END IF;

    /* 0030 installed baseline: 27 exact event IDs and 81 enabled triggers. */
    IF NOT EXISTS (
        SELECT 1 FROM pg_attribute a
         WHERE a.attrelid = to_regclass('"Learner".learner_monthly_targets')
           AND a.attname = 'actual_summary' AND NOT a.attisdropped
           AND format_type(a.atttypid, a.atttypmod) = 'jsonb' AND NOT a.attnotnull
    ) OR to_regprocedure('"Learner".invalidate_monthly_actuals(bigint[])') IS NULL
       OR to_regprocedure('"Learner".monthly_actual_event_8()') IS NULL
    THEN
        RAISE EXCEPTION '0030 installed function/storage baseline is incomplete';
    END IF;
    IF (SELECT count(*) FROM pg_trigger t
         WHERE NOT t.tgisinternal AND t.tgenabled = 'O'
           AND t.tgname ~ '^monthly_actual_event_[0-9]+_(insert|update|delete)$') <> 81
       OR (SELECT count(DISTINCT substring(t.tgname FROM '^monthly_actual_event_([0-9]+)_')::integer)
             FROM pg_trigger t WHERE NOT t.tgisinternal
              AND t.tgname ~ '^monthly_actual_event_[0-9]+_(insert|update|delete)$') <> 27
       OR EXISTS (SELECT 1 FROM pg_trigger t WHERE NOT t.tgisinternal
              AND t.tgname ~ '^monthly_actual_event_(9|15)_(insert|update|delete)$')
       OR EXISTS (
          WITH expected(event_id,schema_name,table_name) AS (VALUES
            (0,'Learner','learner_progress_entries'),
            (1,'Learner','learner_monthly_targets'),
            (2,'Learner','learners'),
            (3,'Learner','learning_reflection_submissions'),
            (4,'Learner','learner_activity_sources'),
            (5,'Learner','learner_activity_reporting_segments'),
            (6,'Learner','learner_journal_rows'),
            (7,'Learner','learner_activity_documents'),
            (8,'Learner','ksb_learner_progress'),
            (10,'Learner','learner_progress_historical_components'),
            (11,'Learner','subject_activity_attempts'),
            (12,'Learner','progress_transfer_requests'),
            (13,'Learner','progress_transfer_items'),
            (14,'Learner','learner_monthly_signatures'),
            (16,'Learner','manual_month_finalization_events'),
            (17,'Learner','source_lms_attendance'),
            (18,'curriculum','live_session_learner_attendance'),
            (19,'curriculum','live_session_occurrences'),
            (20,'curriculum','live_sessions'),
            (21,'curriculum','modules'),
            (22,'curriculum','components'),
            (23,'curriculum','source_activities'),
            (24,'curriculum','source_courses'),
            (25,'curriculum','historical_components'),
            (26,'curriculum','free_courses'),
            (27,'curriculum','free_course_weeks'),
            (28,'curriculum','free_programme_components')
          ), actual AS (
            SELECT substring(t.tgname FROM '^monthly_actual_event_([0-9]+)_')::integer event_id,
                   n.nspname schema_name,c.relname table_name,count(*) trigger_count,
                   bool_and(t.tgenabled='O') all_enabled
              FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid
              JOIN pg_namespace n ON n.oid=c.relnamespace
             WHERE NOT t.tgisinternal
               AND t.tgname ~ '^monthly_actual_event_[0-9]+_(insert|update|delete)$'
             GROUP BY 1,2,3
          )
          SELECT 1 FROM expected e FULL JOIN actual a
            USING(event_id,schema_name,table_name)
          WHERE e.event_id IS NULL OR a.event_id IS NULL
             OR a.trigger_count<>3 OR NOT a.all_enabled
       )
       OR EXISTS (
          SELECT expected.event_id FROM unnest(ARRAY[
              0,1,2,3,4,5,6,7,8,10,11,12,13,14,16,17,18,19,20,21,22,23,24,25,26,27,28
          ]) AS expected(event_id)
          EXCEPT
          SELECT DISTINCT substring(t.tgname FROM '^monthly_actual_event_([0-9]+)_')::integer
            FROM pg_trigger t WHERE NOT t.tgisinternal
             AND t.tgname ~ '^monthly_actual_event_[0-9]+_(insert|update|delete)$'
       )
    THEN
        RAISE EXCEPTION '0030 installed trigger topology differs from the verified baseline';
    END IF;

    /* 0031 attendance, 0032 subject attempts, 0034 assignments. */
    IF EXISTS (
        SELECT 1 FROM (VALUES
          ('curriculum.live_session_learner_attendance', 'monthly_target_id',
           'live_attendance_monthly_target_owner_fk', 'live_attendance_monthly_target_idx'),
          ('"Learner".subject_activity_attempts', 'monthly_target_id',
           'subject_attempt_monthly_target_owner_fk', 'subject_attempt_monthly_target_idx'),
          ('"Learner".learning_reflection_submissions', 'monthly_target_id',
           'assignment_monthly_target_owner_fk', 'assignment_monthly_target_idx')
        ) AS expected(relation_name, column_name, constraint_name, index_name)
        WHERE NOT EXISTS (
            SELECT 1 FROM pg_attribute a
             WHERE a.attrelid = to_regclass(expected.relation_name)
               AND a.attname = expected.column_name AND NOT a.attisdropped
               AND format_type(a.atttypid, a.atttypmod) = 'bigint'
               AND NOT a.attnotnull
        ) OR NOT EXISTS (
            SELECT 1 FROM pg_constraint c
             WHERE c.conrelid = to_regclass(expected.relation_name)
               AND c.conname = expected.constraint_name
               AND c.contype = 'f' AND c.convalidated AND c.confdeltype = 'r'
        ) OR NOT EXISTS (
            SELECT 1 FROM pg_index i JOIN pg_class ci ON ci.oid = i.indexrelid
             WHERE ci.relname = expected.index_name
               AND i.indrelid = to_regclass(expected.relation_name)
               AND i.indisvalid AND i.indisready
               AND regexp_replace(lower(pg_get_expr(i.indpred, i.indrelid)),
                                  '[^a-z0-9_]+', '', 'g') = 'monthly_target_idisnotnull'
        )
    ) THEN
        RAISE EXCEPTION 'Monthly target successor link proof failed';
    END IF;
    IF to_regprocedure('"Learner".monthly_actual_event_11()') IS NULL
       OR pg_get_functiondef('"Learner".monthly_actual_event_11()'::regprocedure)
            NOT ILIKE '%learner_id%'
       OR (SELECT count(*) FROM pg_trigger t
            WHERE t.tgrelid = to_regclass('"Learner".learning_reflection_submissions')
              AND t.tgname ~ '^monthly_actual_event_3_(insert|update|delete)$'
              AND NOT t.tgisinternal AND t.tgenabled = 'O') <> 3
    THEN
        RAISE EXCEPTION '0032/0034 monthly event successor proof failed';
    END IF;

    /* 0033 and 0035 are superseded intermediate layouts; 0036 is authoritative. */
    IF to_regclass('"Learner".source_lms_actual_hours') IS NULL
       OR to_regclass('"Learner".learner_activity_sources') IS NULL
       OR EXISTS (
          SELECT 1 FROM information_schema.columns
           WHERE table_schema = 'Learner' AND (
             (table_name = 'source_lms_actual_hours'
                AND column_name IN ('aptem_id', 'learner_profile_id')) OR
             (table_name = 'learner_activity_sources'
                AND column_name = 'legacy_actual_aptem_id')
           )
       ) OR EXISTS (
          SELECT 1 FROM (VALUES
            ('source_lms_actual_hours', 'legacy_learner_id', 'bigint', 'NO'),
            ('source_lms_actual_hours', 'learner_id', 'bigint', 'YES'),
            ('learner_activity_sources', 'legacy_actual_learner_id', 'bigint', 'YES'),
            ('learner_activity_sources', 'legacy_actual_kind', 'text', 'YES'),
            ('learner_activity_sources', 'legacy_actual_ref', 'text', 'YES')
          ) AS expected(table_name, column_name, data_type, nullable)
          WHERE NOT EXISTS (
            SELECT 1 FROM information_schema.columns c
             WHERE c.table_schema = 'Learner' AND c.table_name = expected.table_name
               AND c.column_name = expected.column_name AND c.data_type = expected.data_type
               AND c.is_nullable = expected.nullable
          )
       )
    THEN
        RAISE EXCEPTION '0036 canonical historical-hours identity proof failed';
    END IF;
    IF (SELECT count(*) FROM pg_constraint c WHERE c.convalidated AND
          (c.conrelid, c.conname) IN (
            (to_regclass('"Learner".source_lms_actual_hours'), 'source_actual_learner_fk'),
            (to_regclass('"Learner".source_lms_actual_hours'), 'source_actual_legacy_owner_uniq'),
            (to_regclass('"Learner".learner_activity_sources'), 'activity_source_legacy_actual_row_fk'),
            (to_regclass('"Learner".learner_activity_sources'), 'activity_source_legacy_actual_complete_key')
          )) <> 4
       OR (SELECT count(*) FROM pg_index i JOIN pg_class ci ON ci.oid=i.indexrelid
            WHERE ci.relname IN ('source_actual_learner_idx','source_actual_learner_month_idx',
                'source_actual_learner_activity_idx','activity_source_legacy_actual_idx')
              AND i.indrelid IN (to_regclass('"Learner".source_lms_actual_hours'),
                                 to_regclass('"Learner".learner_activity_sources'))
              AND i.indisvalid AND i.indisready) <> 4
    THEN
        RAISE EXCEPTION '0036 canonical historical-hours constraint/index proof failed';
    END IF;

    /* 0037, 0038 and 0039 revision/reflection integrity. */
    IF NOT EXISTS (
        SELECT 1 FROM pg_index i JOIN pg_class ci ON ci.oid=i.indexrelid
         WHERE i.indrelid=to_regclass('"Learner".learner_progress_entries')
           AND ci.relname='learner_progress_id_learner_uniq'
           AND i.indisunique AND i.indisvalid AND i.indisready
    ) OR NOT EXISTS (
        SELECT 1 FROM pg_constraint c
         WHERE c.conrelid=to_regclass('"Learner".learner_activity_revisions')
           AND c.conname='learner_activity_revisions_progress_owner_fk'
           AND c.contype='f' AND c.convalidated
    ) OR NOT EXISTS (
        SELECT 1 FROM pg_index i JOIN pg_class ci ON ci.oid=i.indexrelid
         WHERE i.indrelid=to_regclass('"Learner".learner_progress_entries')
           AND ci.relname='reflection_progress_source_unique'
           AND i.indisunique AND i.indisvalid AND i.indisready
    ) OR NOT EXISTS (
        SELECT 1 FROM pg_constraint c
         WHERE c.conrelid=to_regclass('"Learner".learning_reflection_submissions')
           AND c.conname='learning_reflections_progress_owner_fk'
           AND c.contype='f' AND c.convalidated
    ) THEN
        RAISE EXCEPTION '0037/0038 ownership proof failed';
    END IF;
    IF to_regprocedure('"Learner".link_accepted_reflection_progress()') IS NULL
       OR NOT EXISTS (
         SELECT 1 FROM pg_trigger t
          WHERE t.tgrelid=to_regclass('"Learner".learning_reflection_submissions')
            AND t.tgname='reflection_accepted_progress_link'
            AND t.tgfoid=to_regprocedure('"Learner".link_accepted_reflection_progress()')
            AND NOT t.tgisinternal AND t.tgenabled='O'
       ) OR to_regprocedure('"Learner".record_progress_update_revision()') IS NULL
       OR NOT EXISTS (
         SELECT 1 FROM pg_trigger t
          WHERE t.tgrelid=to_regclass('"Learner".learner_progress_entries')
            AND t.tgname='progress_update_revision'
            AND t.tgfoid=to_regprocedure('"Learner".record_progress_update_revision()')
            AND NOT t.tgisinternal AND t.tgenabled='O'
       )
    THEN
        RAISE EXCEPTION '0038/0039 function/trigger proof failed';
    END IF;

    /* 0032 canonical KSB state and Curriculum 0099 dual ownership. */
    IF EXISTS (
      SELECT 1 FROM (VALUES
        ('curriculum','ksb_standard_versions','standard_ref'),
        ('curriculum','ksb_standard_versions','standard_version'),
        ('curriculum','ksb_standard_definitions','id'),
        ('curriculum','ksb_standard_definitions','standard_ref'),
        ('curriculum','ksb_standard_definitions','standard_version'),
        ('curriculum','ksb_standard_definitions','ksb_code'),
        ('curriculum','ksb_source_activity_mappings','source_activity_id'),
        ('curriculum','ksb_source_activity_mappings','standard_ksb_id'),
        ('curriculum','ksb_source_activity_mappings','mapping_status'),
        ('Learner','ksb_learner_activity_mappings','learner_id'),
        ('Learner','ksb_learner_activity_mappings','source_kind'),
        ('Learner','ksb_learner_activity_mappings','activity_id'),
        ('Learner','ksb_learner_progress','progress_id'),
        ('Learner','ksb_learner_progress','position'),
        ('Learner','ksb_learner_progress','standard_ksb_id'),
        ('Learner','ksb_learner_progress','is_excluded'),
        ('Learner','learners','standard_ref'),
        ('Learner','learners','standard_version')
      ) AS expected(schema_name,table_name,column_name)
      WHERE NOT EXISTS (SELECT 1 FROM information_schema.columns c
        WHERE c.table_schema=expected.schema_name AND c.table_name=expected.table_name
          AND c.column_name=expected.column_name)
    ) OR (SELECT count(*) FROM pg_constraint c
      WHERE c.conrelid=to_regclass('curriculum.ksb_component_mappings')
        AND c.convalidated AND c.conname IN (
          'chk_ksb_mapping_owner','fk_ksb_template_component',
          'uq_template_component_standard_ksb','ksb_mappings_component_id_fkey',
          'ksb_mappings_component_standard_unique')) <> 5
    THEN
        RAISE EXCEPTION 'Canonical KSB state/ownership proof failed';
    END IF;

    /* 0033 canonical Free Course ledger identity. */
    IF to_regclass('"Learner".free_course_hours_migration') IS NOT NULL
       OR to_regclass('"Learner".free_course_hours_migration_additional') IS NOT NULL
       OR to_regclass('"Learner".free_course_hours_migration_remaining') IS NOT NULL
       OR EXISTS (
          SELECT 1 FROM (VALUES ('free_course_ref'),('free_component_ref')) e(column_name)
          WHERE NOT EXISTS (SELECT 1 FROM information_schema.columns c
             WHERE c.table_schema='Learner' AND c.table_name='learner_progress_entries'
               AND c.column_name=e.column_name AND c.data_type='character varying'
               AND c.character_maximum_length=128)
       ) OR (SELECT count(*) FROM pg_constraint c
          WHERE c.conrelid=to_regclass('"Learner".learner_progress_entries')
            AND c.convalidated AND c.conname IN (
              'lpe_free_identity_both_or_neither','lpe_free_component_fk','lpe_free_course_fk')) <> 3
       OR (SELECT count(*) FROM pg_index i JOIN pg_class ci ON ci.oid=i.indexrelid
          WHERE i.indrelid=to_regclass('"Learner".learner_progress_entries')
            AND ci.relname IN ('lpe_free_component_ref_idx','lpe_free_course_owner_idx')
            AND i.indisvalid AND i.indisready) <> 2
    THEN
        RAISE EXCEPTION '0033 canonical Free Course identity proof failed';
    END IF;

    /* Curriculum 0100 normalized tutor notifications. */
    IF to_regclass('curriculum.tutor_module_notifications') IS NULL
       OR (SELECT array_agg(c.column_name::text ORDER BY c.column_name)
          FROM information_schema.columns c
          WHERE c.table_schema='curriculum' AND c.table_name='tutor_module_notifications')
          IS DISTINCT FROM ARRAY['attempts','created_at','detail','id','module_catalogue_id',
                                 'status','tutor_id','updated_at']::text[]
       OR NOT EXISTS (SELECT 1 FROM information_schema.columns c
          WHERE c.table_schema='curriculum' AND c.table_name='tutor_module_notifications'
            AND c.column_name='id' AND c.data_type='uuid'
            AND c.column_default ILIKE '%gen_random_uuid()%')
       OR (SELECT count(*) FROM pg_constraint c
          WHERE c.conrelid=to_regclass('curriculum.tutor_module_notifications')
            AND c.convalidated AND c.contype IN ('p','u','f')) < 4
       OR EXISTS (
          SELECT 1 FROM (VALUES
            ('PRIMARY KEY (id)'),
            ('UNIQUE (tutor_id, module_catalogue_id)'),
            ('FOREIGN KEY (tutor_id) REFERENCES curriculum.tutors(id) ON DELETE RESTRICT'),
            ('FOREIGN KEY (module_catalogue_id) REFERENCES curriculum.modules(module_catalogue_id) ON DELETE RESTRICT')
          ) expected(definition)
          WHERE NOT EXISTS (SELECT 1 FROM pg_constraint c
            WHERE c.conrelid=to_regclass('curriculum.tutor_module_notifications')
              AND c.convalidated AND pg_get_constraintdef(c.oid)=expected.definition)
       )
    THEN
        RAISE EXCEPTION '0100 normalized tutor notification proof failed';
    END IF;

    /* Curriculum 0101 durable Module Hours workflow. */
    IF EXISTS (
      SELECT 1 FROM (VALUES
        ('module_hours_defaults', ARRAY['id','module_id','module_key','revision','target_minutes','updated_at']::text[]),
        ('module_hours_operations', ARRAY['actor_id','actor_key','created_at','id','idempotency_key','intent_hash','outcome','preview_nonce']::text[]),
        ('module_hours_operation_items', ARRAY['module_key','operation_id','outcome']::text[]),
        ('module_hours_default_revisions', ARRAY['after_value','before_value','default_id','operation_id','revision']::text[])
      ) AS expected(table_name,column_names)
      WHERE to_regclass('curriculum.'||expected.table_name) IS NULL
         OR (SELECT array_agg(c.column_name ORDER BY c.column_name)
             FROM information_schema.columns c WHERE c.table_schema='curriculum'
              AND c.table_name=expected.table_name) IS DISTINCT FROM expected.column_names
    ) OR (SELECT count(*) FROM pg_index i JOIN pg_class ci ON ci.oid=i.indexrelid
          WHERE ci.relname IN ('module_hours_operations_actor_time','module_hours_items_module')
            AND i.indisvalid AND i.indisready) <> 2
       OR (SELECT count(*) FROM pg_constraint c
          WHERE c.conrelid IN (to_regclass('curriculum.module_hours_defaults'),
              to_regclass('curriculum.module_hours_operations'),
              to_regclass('curriculum.module_hours_operation_items'),
              to_regclass('curriculum.module_hours_default_revisions'))
            AND c.contype='p' AND c.convalidated) <> 4
       OR EXISTS (
          SELECT 1 FROM (VALUES
            ('curriculum.module_hours_defaults',
             'UNIQUE (module_id)'),
            ('curriculum.module_hours_defaults',
             'FOREIGN KEY (module_id) REFERENCES curriculum.modules(module_catalogue_id) ON DELETE SET NULL'),
            ('curriculum.module_hours_operations',
             'UNIQUE (actor_key, idempotency_key)'),
            ('curriculum.module_hours_operations',
             'UNIQUE (actor_key, preview_nonce)'),
            ('curriculum.module_hours_operations',
             'FOREIGN KEY (actor_id) REFERENCES login."Login_accounts"(id) ON DELETE SET NULL'),
            ('curriculum.module_hours_operation_items',
             'FOREIGN KEY (operation_id) REFERENCES curriculum.module_hours_operations(id) ON DELETE RESTRICT'),
            ('curriculum.module_hours_default_revisions',
             'FOREIGN KEY (default_id) REFERENCES curriculum.module_hours_defaults(id) ON DELETE RESTRICT'),
            ('curriculum.module_hours_default_revisions',
             'FOREIGN KEY (operation_id) REFERENCES curriculum.module_hours_operations(id) ON DELETE RESTRICT')
          ) expected(relation_name,definition)
          WHERE NOT EXISTS (SELECT 1 FROM pg_constraint c
            WHERE c.conrelid=to_regclass(expected.relation_name)
              AND c.convalidated AND pg_get_constraintdef(c.oid)=expected.definition)
       )
    THEN
        RAISE EXCEPTION '0101 Module Hours workflow proof failed';
    END IF;
END
$preconditions$;

/* Explicit dependency order. 0042 remains absent and executable. */
WITH batch(ordinal, app, name) AS (VALUES
    (1,  'learner_api', '0030_monthly_actual_summary_events'),
    (2,  'learner_api', '0031_attendance_monthly_target_link'),
    (3,  'learner_api', '0032_subject_attempt_monthly_target_link'),
    (4,  'learner_api', '0033_source_lms_actual_hours_links'),
    (5,  'learner_api', '0034_assignment_monthly_target_link'),
    (6,  'learner_api', '0035_source_lms_actual_hours_profile'),
    (7,  'learner_api', '0036_legacy_hours_current_learner_identity'),
    (8,  'learner_api', '0037_activity_revision_owner_integrity'),
    (9,  'learner_api', '0038_reflection_progress_link'),
    (10, 'learner_api', '0039_progress_update_revisions'),
    (11, 'learner_api', '0032_canonical_ksb_state'),
    (12, 'learner_api', '0033_canonical_free_course_ledger_identity'),
    (13, 'curriculum_api', '0099_canonical_ksb_state'),
    (14, 'curriculum_api', '0100_normalized_tutor_notifications'),
    (15, 'curriculum_api', '0101_module_hours_workflows'),
    (16, 'curriculum_api', '0102_merge_retained_country_calendars'),
    (17, 'learner_api', '0040_merge_learner_branches'),
    (18, 'learner_api', '0041_la06b_model_state')
)
INSERT INTO public.django_migrations(app,name,applied)
SELECT app,name,statement_timestamp() + ordinal * interval '1 microsecond'
FROM batch ORDER BY ordinal;

DO $postchecks$
DECLARE
    missing_rows text;
    broken_edges text;
BEGIN
    SELECT string_agg(format('%s.%s',b.app,b.name),', ' ORDER BY b.ordinal)
      INTO missing_rows FROM (VALUES
        (1,'learner_api','0030_monthly_actual_summary_events'),
        (2,'learner_api','0031_attendance_monthly_target_link'),
        (3,'learner_api','0032_subject_attempt_monthly_target_link'),
        (4,'learner_api','0033_source_lms_actual_hours_links'),
        (5,'learner_api','0034_assignment_monthly_target_link'),
        (6,'learner_api','0035_source_lms_actual_hours_profile'),
        (7,'learner_api','0036_legacy_hours_current_learner_identity'),
        (8,'learner_api','0037_activity_revision_owner_integrity'),
        (9,'learner_api','0038_reflection_progress_link'),
        (10,'learner_api','0039_progress_update_revisions'),
        (11,'learner_api','0032_canonical_ksb_state'),
        (12,'learner_api','0033_canonical_free_course_ledger_identity'),
        (13,'curriculum_api','0099_canonical_ksb_state'),
        (14,'curriculum_api','0100_normalized_tutor_notifications'),
        (15,'curriculum_api','0101_module_hours_workflows'),
        (16,'curriculum_api','0102_merge_retained_country_calendars'),
        (17,'learner_api','0040_merge_learner_branches'),
        (18,'learner_api','0041_la06b_model_state')) b(ordinal,app,name)
      WHERE NOT EXISTS (SELECT 1 FROM public.django_migrations d
        WHERE d.app=b.app AND d.name=b.name);
    IF missing_rows IS NOT NULL THEN
        RAISE EXCEPTION 'Batch 2 recorder postcheck missing: %',missing_rows;
    END IF;

    SELECT string_agg(format('%s.%s -> %s.%s',e.app,e.name,e.dep_app,e.dep_name),', ')
      INTO broken_edges FROM (VALUES
        ('learner_api','0030_monthly_actual_summary_events','learner_api','0029_monthly_actual_summary_storage'),
        ('learner_api','0031_attendance_monthly_target_link','learner_api','0030_monthly_actual_summary_events'),
        ('learner_api','0032_subject_attempt_monthly_target_link','learner_api','0031_attendance_monthly_target_link'),
        ('learner_api','0033_source_lms_actual_hours_links','learner_api','0032_subject_attempt_monthly_target_link'),
        ('learner_api','0034_assignment_monthly_target_link','learner_api','0033_source_lms_actual_hours_links'),
        ('learner_api','0035_source_lms_actual_hours_profile','learner_api','0034_assignment_monthly_target_link'),
        ('learner_api','0036_legacy_hours_current_learner_identity','learner_api','0035_source_lms_actual_hours_profile'),
        ('learner_api','0037_activity_revision_owner_integrity','learner_api','0036_legacy_hours_current_learner_identity'),
        ('learner_api','0038_reflection_progress_link','learner_api','0037_activity_revision_owner_integrity'),
        ('learner_api','0039_progress_update_revisions','learner_api','0038_reflection_progress_link'),
        ('learner_api','0032_canonical_ksb_state','curriculum_api','0098_merge_reconciled_curriculum_heads'),
        ('learner_api','0032_canonical_ksb_state','learner_api','0031_placementcoach_placementcohort_placementgroup_and_more'),
        ('learner_api','0033_canonical_free_course_ledger_identity','learner_api','0032_canonical_ksb_state'),
        ('curriculum_api','0099_canonical_ksb_state','curriculum_api','0098_merge_reconciled_curriculum_heads'),
        ('curriculum_api','0099_canonical_ksb_state','learner_api','0032_canonical_ksb_state'),
        ('curriculum_api','0100_normalized_tutor_notifications','curriculum_api','0099_canonical_ksb_state'),
        ('curriculum_api','0101_module_hours_workflows','curriculum_api','0100_normalized_tutor_notifications'),
        ('curriculum_api','0102_merge_retained_country_calendars','curriculum_api','0101_module_hours_workflows'),
        ('curriculum_api','0102_merge_retained_country_calendars','curriculum_api','0093_official_england_holidays_only'),
        ('learner_api','0040_merge_learner_branches','learner_api','0028_attendance_mode_history'),
        ('learner_api','0040_merge_learner_branches','learner_api','0033_canonical_free_course_ledger_identity'),
        ('learner_api','0040_merge_learner_branches','learner_api','0039_progress_update_revisions'),
        ('learner_api','0041_la06b_model_state','learner_api','0040_merge_learner_branches')
      ) e(app,name,dep_app,dep_name)
      WHERE NOT EXISTS (SELECT 1 FROM public.django_migrations d
        WHERE d.app=e.dep_app AND d.name=e.dep_name);
    IF broken_edges IS NOT NULL THEN
        RAISE EXCEPTION 'Batch 2 dependency postcheck failed: %',broken_edges;
    END IF;

    IF (SELECT count(*) FROM public.django_migrations d JOIN (VALUES
        ('learner_api','0030_monthly_actual_summary_events'),
        ('learner_api','0031_attendance_monthly_target_link'),
        ('learner_api','0032_subject_attempt_monthly_target_link'),
        ('learner_api','0033_source_lms_actual_hours_links'),
        ('learner_api','0034_assignment_monthly_target_link'),
        ('learner_api','0035_source_lms_actual_hours_profile'),
        ('learner_api','0036_legacy_hours_current_learner_identity'),
        ('learner_api','0037_activity_revision_owner_integrity'),
        ('learner_api','0038_reflection_progress_link'),
        ('learner_api','0039_progress_update_revisions'),
        ('learner_api','0032_canonical_ksb_state'),
        ('learner_api','0033_canonical_free_course_ledger_identity'),
        ('curriculum_api','0099_canonical_ksb_state'),
        ('curriculum_api','0100_normalized_tutor_notifications'),
        ('curriculum_api','0101_module_hours_workflows'),
        ('curriculum_api','0102_merge_retained_country_calendars'),
        ('learner_api','0040_merge_learner_branches'),
        ('learner_api','0041_la06b_model_state')) b(app,name) USING(app,name)) <> 18 THEN
        RAISE EXCEPTION 'Batch 2 postcheck expected exactly 18 new recorder rows';
    END IF;
    IF EXISTS (SELECT 1 FROM public.django_migrations
      WHERE app='learner_api' AND name='0042_canonical_monthly_actual_invalidation') THEN
        RAISE EXCEPTION '0042 must remain unrecorded so its forward operation can execute';
    END IF;
END
$postchecks$;

SELECT app,name,applied FROM public.django_migrations
WHERE (app,name) IN (
  ('learner_api','0030_monthly_actual_summary_events'),
  ('learner_api','0031_attendance_monthly_target_link'),
  ('learner_api','0032_subject_attempt_monthly_target_link'),
  ('learner_api','0033_source_lms_actual_hours_links'),
  ('learner_api','0034_assignment_monthly_target_link'),
  ('learner_api','0035_source_lms_actual_hours_profile'),
  ('learner_api','0036_legacy_hours_current_learner_identity'),
  ('learner_api','0037_activity_revision_owner_integrity'),
  ('learner_api','0038_reflection_progress_link'),
  ('learner_api','0039_progress_update_revisions'),
  ('learner_api','0032_canonical_ksb_state'),
  ('learner_api','0033_canonical_free_course_ledger_identity'),
  ('curriculum_api','0099_canonical_ksb_state'),
  ('curriculum_api','0100_normalized_tutor_notifications'),
  ('curriculum_api','0101_module_hours_workflows'),
  ('curriculum_api','0102_merge_retained_country_calendars'),
  ('learner_api','0040_merge_learner_branches'),
  ('learner_api','0041_la06b_model_state'))
ORDER BY applied,app,name;

-- REHEARSAL DEFAULT. For approved execution, replace only this with COMMIT.
ROLLBACK;

WITH all_candidates(app,name) AS (VALUES
  ('learner_api','0029_monthly_actual_summary_storage'),
  ('learner_api','0030_monthly_actual_summary_events'),
  ('learner_api','0031_attendance_monthly_target_link'),
  ('learner_api','0031_placementcoach_placementcohort_placementgroup_and_more'),
  ('learner_api','0032_canonical_ksb_state'),
  ('learner_api','0032_subject_attempt_monthly_target_link'),
  ('learner_api','0033_canonical_free_course_ledger_identity'),
  ('learner_api','0033_source_lms_actual_hours_links'),
  ('learner_api','0034_assignment_monthly_target_link'),
  ('learner_api','0035_source_lms_actual_hours_profile'),
  ('learner_api','0036_legacy_hours_current_learner_identity'),
  ('learner_api','0037_activity_revision_owner_integrity'),
  ('learner_api','0038_reflection_progress_link'),
  ('learner_api','0039_progress_update_revisions'),
  ('learner_api','0040_merge_learner_branches'),
  ('learner_api','0041_la06b_model_state'),
  ('learner_api','0042_canonical_monthly_actual_invalidation'),
  ('curriculum_api','0085_drop_modules_weeks_number'),
  ('curriculum_api','0088_module_schedule_mode'),
  ('curriculum_api','0089_free_course_content_soft_delete'),
  ('curriculum_api','0089_module_week_starts_on'),
  ('curriculum_api','0090_delivery_calendars'),
  ('curriculum_api','0090_free_course_video_changes'),
  ('curriculum_api','0091_curriculum_video_source'),
  ('curriculum_api','0091_module_week_boundary_mode'),
  ('curriculum_api','0092_england_only_holiday_calendars'),
  ('curriculum_api','0093_official_england_holidays_only'),
  ('curriculum_api','0098_merge_reconciled_curriculum_heads'),
  ('curriculum_api','0099_canonical_ksb_state'),
  ('curriculum_api','0100_normalized_tutor_notifications'),
  ('curriculum_api','0101_module_hours_workflows'),
  ('curriculum_api','0102_merge_retained_country_calendars')
), state AS (
  SELECT count(*) FILTER (WHERE d.name IS NOT NULL) recorded_count,
         count(*) FILTER (WHERE c.app='learner_api' AND d.name IS NOT NULL) learner_count,
         count(*) FILTER (WHERE c.app='curriculum_api' AND d.name IS NOT NULL) curriculum_count,
         bool_or(c.app='learner_api' AND c.name='0042_canonical_monthly_actual_invalidation'
                 AND d.name IS NOT NULL) AS migration_0042_recorded
  FROM all_candidates c LEFT JOIN public.django_migrations d USING(app,name)
)
SELECT current_database() database_name,
       current_setting('neon.branch_id',true) branch_id,
       recorded_count,learner_count,curriculum_count,migration_0042_recorded,
       CASE
         WHEN recorded_count=13 AND NOT migration_0042_recorded THEN 'REHEARSAL_ROLLED_BACK'
         WHEN recorded_count=31 AND NOT migration_0042_recorded THEN 'BATCH_2_COMMITTED_RUN_0042_BEFORE_RESUME'
         ELSE 'UNEXPECTED_PARTIAL_STATE'
       END batch_status
FROM state;
