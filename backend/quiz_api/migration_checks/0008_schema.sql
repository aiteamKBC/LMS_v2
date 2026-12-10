-- SPECIFICATION ONLY: do not run against Neon without explicit authorization.
-- Execute in BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY;
-- SET LOCAL statement_timeout='30s'; SET LOCAL lock_timeout='2s'; ... ROLLBACK;
SELECT current_database(), current_user, current_setting('transaction_read_only'), version();
SELECT table_schema,table_name,column_name,data_type,udt_name,is_nullable,column_default,
       character_maximum_length
FROM information_schema.columns
WHERE table_schema IN ('curriculum','Learner','structured_manual_activities')
ORDER BY table_schema,table_name,ordinal_position;
SELECT n.nspname,c.relname,c.relrowsecurity,c.relforcerowsecurity,
       pg_get_userbyid(c.relowner) AS owner
FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
WHERE n.nspname IN ('curriculum','Learner','structured_manual_activities') AND c.relkind IN ('r','p');
SELECT n.nspname,c.relname,k.conname,k.contype,k.convalidated,pg_get_constraintdef(k.oid)
FROM pg_constraint k JOIN pg_class c ON c.oid=k.conrelid JOIN pg_namespace n ON n.oid=c.relnamespace
WHERE n.nspname IN ('curriculum','Learner','structured_manual_activities');
SELECT schemaname,tablename,indexname,indexdef FROM pg_indexes
WHERE schemaname IN ('curriculum','Learner','structured_manual_activities');
SELECT n.nspname,c.relname,t.tgname,t.tgenabled,pg_get_triggerdef(t.oid)
FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace
WHERE n.nspname IN ('curriculum','Learner','structured_manual_activities') AND NOT t.tgisinternal;
SELECT * FROM pg_policies WHERE schemaname IN ('curriculum','Learner','structured_manual_activities');
SELECT to_regclass('curriculum.quiz_free_component_links') AS existing_target;
SELECT to_regclass('curriculum.quiz_defaults') AS pending_0007_drop_target,
       to_regclass('curriculum.free_course_authoring_idempotency') AS prerequisite_0084_table;
SELECT table_schema,table_name FROM information_schema.tables
WHERE table_name='django_migrations' ORDER BY table_schema;
-- Supplied history ends at quiz_api 0006; 0007/0008 pending and curriculum 0084
-- unrecorded. Inspect ALL dependencies (0083 and learner 0025 included) after
-- locating the recorder. Never infer application from existing columns or fake it.
-- After locating the actual django_migrations schema, separately SELECT app,name
-- for quiz_api/curriculum_api. Do not assume search_path or migration history.
