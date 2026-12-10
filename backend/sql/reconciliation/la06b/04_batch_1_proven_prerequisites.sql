/*
LA-06 reconciliation batch 1: proven prerequisite recorder adoption.

Default mode is REHEARSAL: the final transaction control statement is ROLLBACK.
After a successful rehearsal and owner review, change only that one ROLLBACK to
COMMIT and execute the complete script again in the Neon Dev SQL Editor.

This batch changes only public.django_migrations. It performs no application
table DDL and no business-data DML. It is deliberately non-idempotent: any
candidate already recorded causes a hard failure so partial/manual adoption is
never hidden.
*/

BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';
SET LOCAL idle_in_transaction_session_timeout = '5min';
SET LOCAL application_name = 'LA-06 batch 1 rehearsal';

-- Fail before taking a recorder lock if this is not the exact approved Dev DB.
DO $environment_guard$
BEGIN
    IF current_database() IS DISTINCT FROM 'neondb'
       OR current_setting('neon.branch_id', true)
            IS DISTINCT FROM 'br-raspy-sky-abvs8lq9'
    THEN
        RAISE EXCEPTION USING
            MESSAGE = 'LA-06 batch 1 is restricted to neondb on br-raspy-sky-abvs8lq9',
            ERRCODE = '55000';
    END IF;

    IF current_setting('transaction_read_only') <> 'off' THEN
        RAISE EXCEPTION USING
            MESSAGE = 'LA-06 batch 1 requires the writable Neon Dev branch; Production must remain read-only',
            ERRCODE = '25006';
    END IF;

    IF to_regclass('public.django_migrations') IS NULL THEN
        RAISE EXCEPTION 'public.django_migrations is missing';
    END IF;
END
$environment_guard$;

-- Serialize LA-06 reconciliation and prevent concurrent recorder changes.
SELECT pg_advisory_xact_lock(hashtextextended('LMS_v2:LA-06:br-raspy-sky-abvs8lq9', 0));
LOCK TABLE public.django_migrations IN SHARE ROW EXCLUSIVE MODE;

DO $preconditions$
DECLARE
    missing_prerequisites text;
    already_recorded text;
    bad_columns text;
BEGIN
    -- Recorder prerequisites that are outside this 32-candidate set.
    SELECT string_agg(format('%s.%s', p.app, p.name), ', ' ORDER BY p.app, p.name)
      INTO missing_prerequisites
      FROM (VALUES
          ('curriculum_api', '0084_free_course_authoring_prerequisites'),
          ('curriculum_api', '0087_free_course_compatible_fields'),
          ('learner_api', '0028_source_lms_alias_profile_aptem_integrity'),
          ('learner_api', '0030_canonical_free_course_attempts')
      ) AS p(app, name)
     WHERE NOT EXISTS (
         SELECT 1 FROM public.django_migrations d
          WHERE d.app = p.app AND d.name = p.name
     );
    IF missing_prerequisites IS NOT NULL THEN
        RAISE EXCEPTION 'Missing recorder prerequisites: %', missing_prerequisites;
    END IF;

    -- The first batch is valid only from the fully unrecorded 32-candidate state.
    SELECT string_agg(format('%s.%s', c.app, c.name), ', ' ORDER BY c.app, c.name)
      INTO already_recorded
      FROM (VALUES
          ('learner_api', '0029_monthly_actual_summary_storage'),
          ('learner_api', '0030_monthly_actual_summary_events'),
          ('learner_api', '0031_attendance_monthly_target_link'),
          ('learner_api', '0031_placementcoach_placementcohort_placementgroup_and_more'),
          ('learner_api', '0032_canonical_ksb_state'),
          ('learner_api', '0032_subject_attempt_monthly_target_link'),
          ('learner_api', '0033_canonical_free_course_ledger_identity'),
          ('learner_api', '0033_source_lms_actual_hours_links'),
          ('learner_api', '0034_assignment_monthly_target_link'),
          ('learner_api', '0035_source_lms_actual_hours_profile'),
          ('learner_api', '0036_legacy_hours_current_learner_identity'),
          ('learner_api', '0037_activity_revision_owner_integrity'),
          ('learner_api', '0038_reflection_progress_link'),
          ('learner_api', '0039_progress_update_revisions'),
          ('learner_api', '0040_merge_learner_branches'),
          ('learner_api', '0041_la06b_model_state'),
          ('learner_api', '0042_canonical_monthly_actual_invalidation'),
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
          ('curriculum_api', '0099_canonical_ksb_state'),
          ('curriculum_api', '0100_normalized_tutor_notifications'),
          ('curriculum_api', '0101_module_hours_workflows'),
          ('curriculum_api', '0102_merge_retained_country_calendars')
      ) AS c(app, name)
      JOIN public.django_migrations d USING (app, name);
    IF already_recorded IS NOT NULL THEN
        RAISE EXCEPTION 'Candidate recorder state changed; already recorded: %', already_recorded;
    END IF;

    /* curriculum_api.0085, .0088, .0089_module_week_starts_on and
       .0091_module_week_boundary_mode. */
    IF to_regclass('curriculum.modules') IS NULL
       OR EXISTS (
           SELECT 1 FROM information_schema.columns
            WHERE table_schema = 'curriculum' AND table_name = 'modules'
              AND column_name = 'weeks_number'
       )
    THEN
        RAISE EXCEPTION '0085 physical proof failed: curriculum.modules.weeks_number must be absent';
    END IF;

    SELECT string_agg(required.column_name, ', ' ORDER BY required.column_name)
      INTO bad_columns
      FROM (VALUES
          ('schedule_mode', 'character varying', 16, 'NO'),
          ('week_starts_on', 'character varying', 9, 'YES'),
          ('week_boundary_mode', 'character varying', 16, 'YES')
      ) AS required(column_name, data_type, max_length, nullable)
      LEFT JOIN information_schema.columns c
        ON c.table_schema = 'curriculum' AND c.table_name = 'modules'
       AND c.column_name = required.column_name
     WHERE c.column_name IS NULL
        OR c.data_type <> required.data_type
        OR c.character_maximum_length <> required.max_length
        OR c.is_nullable <> required.nullable;
    IF bad_columns IS NOT NULL THEN
        RAISE EXCEPTION 'Module schedule column proof failed: %', bad_columns;
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM information_schema.columns
         WHERE table_schema = 'curriculum' AND table_name = 'modules'
           AND column_name = 'schedule_mode'
           AND column_default ILIKE '%group%'
    ) THEN
        RAISE EXCEPTION '0088 physical proof failed: schedule_mode default is not group';
    END IF;

    /* curriculum_api.0090_delivery_calendars is superseded by the approved
       normalized calendar contract. Never recreate calendar_policy. */
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
         WHERE table_schema = 'curriculum'
           AND table_name IN ('modules', 'cohorts')
           AND column_name = 'calendar_policy'
    ) OR (
        SELECT count(*)
          FROM information_schema.columns
         WHERE table_schema = 'curriculum'
           AND table_name IN ('modules', 'cohorts')
           AND column_name IN (
               'calendar_country_code', 'observe_public_holidays',
               'weekend_days_mode', 'weekend_days'
           )
    ) <> 8 THEN
        RAISE EXCEPTION '0090 supersession proof failed: normalized calendar columns do not match';
    END IF;

    /* curriculum_api.0089_free_course_content_soft_delete. */
    IF to_regclass('curriculum.free_course_weeks') IS NULL
       OR to_regclass('curriculum.free_programme_components') IS NULL
       OR (
          SELECT count(*) FROM information_schema.columns
           WHERE table_schema = 'curriculum'
             AND table_name IN ('free_course_weeks', 'free_programme_components')
             AND column_name IN ('deleted_at', 'active_display_order')
       ) <> 4
       OR EXISTS (
          SELECT 1
            FROM (VALUES
                ('free_course_weeks', 'active_display_order'),
                ('free_programme_components', 'active_display_order')
            ) AS expected(table_name, column_name)
           WHERE NOT EXISTS (
               SELECT 1
                 FROM pg_attribute a
                WHERE a.attrelid = to_regclass('curriculum.' || expected.table_name)
                  AND a.attname = expected.column_name
                  AND NOT a.attisdropped AND a.attgenerated = 's'
                  AND pg_get_expr(
                      (SELECT d.adbin FROM pg_attrdef d
                        WHERE d.adrelid = a.attrelid AND d.adnum = a.attnum),
                      a.attrelid
                  ) ILIKE '%deleted_at%display_order%'
           )
       )
    THEN
        RAISE EXCEPTION '0089 soft-delete physical proof failed';
    END IF;
    IF (
        SELECT count(*)
          FROM pg_constraint c
         WHERE (c.conrelid, c.conname) IN (
             (to_regclass('curriculum.free_course_weeks'),
              'free_course_weeks_course_display_order_uniq'),
             (to_regclass('curriculum.free_programme_components'),
              'free_components_week_display_order_uniq')
         )
           AND c.contype = 'u' AND c.convalidated
           AND c.condeferrable AND c.condeferred
    ) <> 2 THEN
        RAISE EXCEPTION '0089 active ordering constraint proof failed';
    END IF;

    /* curriculum_api.0090_free_course_video_changes. */
    IF to_regprocedure('curriculum.capture_free_course_bunny_video_change()') IS NULL
       OR NOT EXISTS (
           SELECT 1
             FROM pg_trigger t
            WHERE t.tgrelid = to_regclass('curriculum.free_programme_components')
              AND t.tgname = 'bunny_free_course_video_source_changed'
              AND NOT t.tgisinternal AND t.tgenabled = 'O'
              AND t.tgfoid = to_regprocedure(
                  'curriculum.capture_free_course_bunny_video_change()'
              )
       )
    THEN
        RAISE EXCEPTION '0090 Free Course video capture proof failed';
    END IF;

    /* curriculum_api.0091_curriculum_video_source. */
    IF to_regclass('public.curriculum_video_source') IS NULL
       OR to_regclass('public.curriculum_video_import') IS NULL
       OR (
           SELECT array_agg(a.attname::text ORDER BY a.attname)
             FROM pg_attribute a
            WHERE a.attrelid = to_regclass('public.curriculum_video_source')
              AND a.attnum > 0 AND NOT a.attisdropped
       ) IS DISTINCT FROM ARRAY[
           'created_at', 'library_id', 'owner_import_id', 'source_key'
       ]::text[]
       OR NOT EXISTS (
           SELECT 1 FROM pg_constraint c
            WHERE c.conrelid = to_regclass('public.curriculum_video_source')
              AND c.contype = 'p'
              AND pg_get_constraintdef(c.oid) = 'PRIMARY KEY (source_key)'
       )
       OR NOT EXISTS (
           SELECT 1 FROM pg_constraint c
            WHERE c.conrelid = to_regclass('public.curriculum_video_source')
              AND c.contype = 'f'
              AND c.confrelid = to_regclass('public.curriculum_video_import')
              AND pg_get_constraintdef(c.oid) ILIKE
                  'FOREIGN KEY (owner_import_id) REFERENCES %curriculum_video_import%(id)%'
       )
    THEN
        RAISE EXCEPTION '0091 video source registry proof failed';
    END IF;

    /* learner_api.0031_placement... is state-only, but its canonical unmanaged
       relations must still satisfy the projected columns. */
    IF to_regclass('curriculum.coaches') IS NULL
       OR to_regclass('curriculum.cohorts') IS NULL
       OR to_regclass('curriculum.groups') IS NULL
       OR to_regclass('curriculum.programmes') IS NULL
       OR EXISTS (
           SELECT 1
             FROM (VALUES
                 ('coaches', 'id'), ('coaches', 'name'),
                 ('coaches', 'email'), ('coaches', 'status'),
                 ('cohorts', 'cohort_id'), ('cohorts', 'cohort_name'),
                 ('cohorts', 'programme_id'),
                 ('groups', 'group_id'), ('groups', 'group_name'),
                 ('groups', 'programme_id'), ('groups', 'cohort_id'),
                 ('programmes', 'programme_id'), ('programmes', 'name')
             ) AS expected(table_name, column_name)
            WHERE NOT EXISTS (
                SELECT 1 FROM information_schema.columns c
                 WHERE c.table_schema = 'curriculum'
                   AND c.table_name = expected.table_name
                   AND c.column_name = expected.column_name
            )
       )
    THEN
        RAISE EXCEPTION '0031 placement state projection proof failed';
    END IF;

    /* learner_api.0029_monthly_actual_summary_storage. */
    IF to_regclass('"Learner".learner_monthly_targets') IS NULL
       OR to_regclass('"Learner".learner_progress_entries') IS NULL
       OR EXISTS (
           SELECT 1
             FROM (VALUES
                 ('learner_monthly_targets', 'actual_seconds_total', 'bigint'),
                 ('learner_monthly_targets', 'actual_updated_at', 'timestamp with time zone'),
                 ('learner_progress_entries', 'monthly_target_id', 'bigint')
             ) AS expected(table_name, column_name, formatted_type)
            WHERE NOT EXISTS (
                SELECT 1
                  FROM pg_attribute a
                 WHERE a.attrelid = to_regclass(
                     format('%I.%I', 'Learner', expected.table_name)
                 )
                   AND a.attname = expected.column_name
                   AND NOT a.attisdropped AND NOT a.attnotnull
                   AND format_type(a.atttypid, a.atttypmod) = expected.formatted_type
                   AND NOT EXISTS (
                       SELECT 1 FROM pg_attrdef d
                        WHERE d.adrelid = a.attrelid AND d.adnum = a.attnum
                   )
            )
       )
    THEN
        RAISE EXCEPTION '0029 monthly actual storage column proof failed';
    END IF;

    IF (
        SELECT count(*) FROM pg_constraint c
         WHERE c.conrelid = to_regclass('"Learner".learner_monthly_targets')
           AND c.conname IN (
               'learner_monthly_actual_seconds_nonnegative',
               'learner_monthly_actual_state_complete',
               'learner_monthly_targets_id_learner_uniq'
           ) AND c.convalidated
    ) <> 3
       OR NOT EXISTS (
           SELECT 1 FROM pg_constraint c
            WHERE c.conrelid = to_regclass('"Learner".learner_progress_entries')
              AND c.conname = 'learner_progress_monthly_target_owner_fk'
              AND c.contype = 'f' AND c.convalidated
              AND c.confrelid = to_regclass('"Learner".learner_monthly_targets')
              AND c.confdeltype = 'r'
              AND pg_get_constraintdef(c.oid) ILIKE
                  'FOREIGN KEY (monthly_target_id, learner_id) REFERENCES %learner_monthly_targets%(id, learner_id) ON DELETE RESTRICT%'
       )
       OR NOT EXISTS (
           SELECT 1
             FROM pg_index i
             JOIN pg_class ci ON ci.oid = i.indexrelid
            WHERE i.indrelid = to_regclass('"Learner".learner_progress_entries')
              AND ci.relname = 'learner_progress_monthly_target_idx'
              AND i.indisvalid AND i.indisready
              AND regexp_replace(
                  lower(pg_get_expr(i.indpred, i.indrelid)),
                  '[^a-z0-9_]+', '', 'g'
              ) = 'monthly_target_idisnotnull'
       )
    THEN
        RAISE EXCEPTION '0029 monthly actual constraint/index proof failed';
    END IF;
END
$preconditions$;

-- Dependency order is explicit. Applied timestamps retain that order.
WITH batch(ordinal, app, name) AS (VALUES
    (1,  'curriculum_api', '0085_drop_modules_weeks_number'),
    (2,  'curriculum_api', '0088_module_schedule_mode'),
    (3,  'curriculum_api', '0089_free_course_content_soft_delete'),
    (4,  'curriculum_api', '0089_module_week_starts_on'),
    (5,  'curriculum_api', '0090_delivery_calendars'),
    (6,  'curriculum_api', '0090_free_course_video_changes'),
    (7,  'curriculum_api', '0091_curriculum_video_source'),
    (8,  'curriculum_api', '0091_module_week_boundary_mode'),
    (9,  'curriculum_api', '0092_england_only_holiday_calendars'),
    (10, 'curriculum_api', '0093_official_england_holidays_only'),
    (11, 'curriculum_api', '0098_merge_reconciled_curriculum_heads'),
    (12, 'learner_api', '0029_monthly_actual_summary_storage'),
    (13, 'learner_api', '0031_placementcoach_placementcohort_placementgroup_and_more')
)
INSERT INTO public.django_migrations(app, name, applied)
SELECT app, name, statement_timestamp() + ordinal * interval '1 microsecond'
  FROM batch
 ORDER BY ordinal;

DO $postchecks$
DECLARE
    missing_batch_rows text;
    missing_dependencies text;
BEGIN
    SELECT string_agg(format('%s.%s', b.app, b.name), ', ' ORDER BY b.ordinal)
      INTO missing_batch_rows
      FROM (VALUES
          (1,  'curriculum_api', '0085_drop_modules_weeks_number'),
          (2,  'curriculum_api', '0088_module_schedule_mode'),
          (3,  'curriculum_api', '0089_free_course_content_soft_delete'),
          (4,  'curriculum_api', '0089_module_week_starts_on'),
          (5,  'curriculum_api', '0090_delivery_calendars'),
          (6,  'curriculum_api', '0090_free_course_video_changes'),
          (7,  'curriculum_api', '0091_curriculum_video_source'),
          (8,  'curriculum_api', '0091_module_week_boundary_mode'),
          (9,  'curriculum_api', '0092_england_only_holiday_calendars'),
          (10, 'curriculum_api', '0093_official_england_holidays_only'),
          (11, 'curriculum_api', '0098_merge_reconciled_curriculum_heads'),
          (12, 'learner_api', '0029_monthly_actual_summary_storage'),
          (13, 'learner_api', '0031_placementcoach_placementcohort_placementgroup_and_more')
      ) AS b(ordinal, app, name)
     WHERE NOT EXISTS (
         SELECT 1 FROM public.django_migrations d
          WHERE d.app = b.app AND d.name = b.name
     );
    IF missing_batch_rows IS NOT NULL THEN
        RAISE EXCEPTION 'Batch recorder postcheck failed; missing: %', missing_batch_rows;
    END IF;

    SELECT string_agg(format('%s.%s -> %s.%s', e.app, e.name, e.dep_app, e.dep_name),
                      ', ' ORDER BY e.app, e.name)
      INTO missing_dependencies
      FROM (VALUES
          ('curriculum_api', '0085_drop_modules_weeks_number',
           'curriculum_api', '0084_free_course_authoring_prerequisites'),
          ('curriculum_api', '0088_module_schedule_mode',
           'curriculum_api', '0087_free_course_compatible_fields'),
          ('curriculum_api', '0089_free_course_content_soft_delete',
           'curriculum_api', '0088_module_schedule_mode'),
          ('curriculum_api', '0089_module_week_starts_on',
           'curriculum_api', '0088_module_schedule_mode'),
          ('curriculum_api', '0090_delivery_calendars',
           'curriculum_api', '0089_module_week_starts_on'),
          ('curriculum_api', '0090_free_course_video_changes',
           'curriculum_api', '0089_free_course_content_soft_delete'),
          ('curriculum_api', '0091_curriculum_video_source',
           'curriculum_api', '0090_free_course_video_changes'),
          ('curriculum_api', '0091_module_week_boundary_mode',
           'curriculum_api', '0090_delivery_calendars'),
          ('curriculum_api', '0092_england_only_holiday_calendars',
           'curriculum_api', '0091_module_week_boundary_mode'),
          ('curriculum_api', '0093_official_england_holidays_only',
           'curriculum_api', '0092_england_only_holiday_calendars'),
          ('curriculum_api', '0098_merge_reconciled_curriculum_heads',
           'curriculum_api', '0085_drop_modules_weeks_number'),
          ('curriculum_api', '0098_merge_reconciled_curriculum_heads',
           'curriculum_api', '0091_curriculum_video_source'),
          ('curriculum_api', '0098_merge_reconciled_curriculum_heads',
           'curriculum_api', '0091_module_week_boundary_mode'),
          ('learner_api', '0029_monthly_actual_summary_storage',
           'learner_api', '0028_source_lms_alias_profile_aptem_integrity'),
          ('learner_api', '0031_placementcoach_placementcohort_placementgroup_and_more',
           'learner_api', '0030_canonical_free_course_attempts')
      ) AS e(app, name, dep_app, dep_name)
     WHERE NOT EXISTS (
         SELECT 1 FROM public.django_migrations d
          WHERE d.app = e.dep_app AND d.name = e.dep_name
     );
    IF missing_dependencies IS NOT NULL THEN
        RAISE EXCEPTION 'Batch dependency postcheck failed: %', missing_dependencies;
    END IF;

    IF (
        SELECT count(*)
          FROM public.django_migrations d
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
         )
    ) <> 13 THEN
        RAISE EXCEPTION 'Batch postcheck expected exactly 13 recorder rows';
    END IF;
END
$postchecks$;

SELECT app, name, applied
  FROM public.django_migrations
 WHERE (app, name) IN (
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
 )
 ORDER BY applied, app, name;

-- REHEARSAL DEFAULT. For the approved execution, replace only ROLLBACK with COMMIT.
ROLLBACK;

-- Outside the transaction: 0 means rehearsal rolled back; 13 means approved
-- execution committed. Any other value is an unexpected partial state.
SELECT current_database() AS database_name,
       current_setting('neon.branch_id', true) AS branch_id,
       count(*) AS persisted_batch_rows,
       CASE count(*)
           WHEN 0 THEN 'REHEARSAL_ROLLED_BACK'
           WHEN 13 THEN 'BATCH_1_COMMITTED'
           ELSE 'UNEXPECTED_PARTIAL_STATE'
       END AS batch_status
  FROM public.django_migrations
 WHERE (app, name) IN (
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
 );
