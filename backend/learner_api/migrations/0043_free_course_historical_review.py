"""Normalized, assignment-scoped historical Free Course review. No recovery data."""
from django.db import migrations

SQL = r'''
CREATE TABLE "Learner".learner_free_course_historical_activities (
 assignment_id bigint NOT NULL REFERENCES "Learner".learner_free_courses(id) ON DELETE RESTRICT,
 historical_component_ref varchar NOT NULL REFERENCES curriculum.historical_components(id) ON DELETE RESTRICT,
 existing_free_component_ref varchar REFERENCES curriculum.free_programme_components(id) ON DELETE RESTRICT,
 source_position integer NOT NULL CHECK (source_position >= 0),
 display_ordinal integer NOT NULL CHECK (display_ordinal > 0),
 PRIMARY KEY (assignment_id,historical_component_ref),
 UNIQUE (assignment_id,display_ordinal)
);
ALTER TABLE "Learner".subject_activity_attempts ADD COLUMN historical_component_ref varchar
 REFERENCES curriculum.historical_components(id) ON DELETE RESTRICT;
CREATE INDEX subject_attempt_historical_owner_idx ON "Learner".subject_activity_attempts
 (learner_id,historical_component_ref) WHERE historical_component_ref IS NOT NULL;
ALTER TABLE "Learner".subject_activity_attempts DROP CONSTRAINT subject_attempt_identity_required;
ALTER TABLE "Learner".subject_activity_attempts ADD CONSTRAINT subject_attempt_identity_required CHECK (
 source_activity_fk IS NOT NULL OR (free_component_ref IS NOT NULL AND source_activity_snapshot IS NOT NULL)
 OR (historical_component_ref IS NOT NULL AND source_activity_snapshot IS NOT NULL));
ALTER TABLE "Learner".subject_activity_attempts DROP CONSTRAINT subject_attempt_legacy_identity_required;
ALTER TABLE "Learner".subject_activity_attempts ADD CONSTRAINT subject_attempt_legacy_identity_required CHECK (
 (free_component_ref IS NOT NULL AND source_activity_snapshot IS NOT NULL)
 OR (source_activity_fk IS NOT NULL AND enrolment_id IS NOT NULL AND aptem_id IS NOT NULL AND group_id IS NOT NULL AND activity_id IS NOT NULL)
 OR (historical_component_ref IS NOT NULL AND source_activity_snapshot IS NOT NULL));
ALTER TABLE "Learner".subject_activity_attempts ADD CONSTRAINT historical_attempt_identity_exclusive CHECK (
 historical_component_ref IS NULL OR (source_activity_fk IS NULL AND free_component_ref IS NULL
 AND enrolment_id IS NULL AND aptem_id IS NULL AND group_id IS NULL AND activity_id IS NULL
 AND monthly_target_id IS NULL AND submitted_at IS NOT NULL));
CREATE FUNCTION "Learner".guard_free_course_historical_review() RETURNS trigger LANGUAGE plpgsql AS $guard$
DECLARE candidate jsonb; previous jsonb;
BEGIN
 candidate := CASE WHEN TG_OP='DELETE' THEN to_jsonb(OLD) ELSE to_jsonb(NEW) END;
 previous := CASE WHEN TG_OP='UPDATE' THEN to_jsonb(OLD) ELSE candidate END;
 IF TG_TABLE_NAME='subject_activity_attempts' THEN
  IF TG_OP<>'INSERT' AND OLD.historical_component_ref IS NOT NULL THEN
   RAISE EXCEPTION 'Historical attempts are immutable';
  END IF;
  IF TG_OP<>'DELETE' AND NEW.historical_component_ref IS NOT NULL THEN
   IF current_setting('lms.historical_recovery',true) IS DISTINCT FROM 'verified-original-attempts'
    OR TG_OP<>'INSERT' OR NOT EXISTS (
      SELECT 1 FROM "Learner".learner_free_course_historical_activities l
      JOIN "Learner".learner_free_courses e ON e.id=l.assignment_id
      JOIN curriculum.historical_components h ON h.id=l.historical_component_ref
      WHERE e.learner_id=NEW.learner_id AND h.id=NEW.historical_component_ref
      AND h.historical_only AND h.deleted_at IS NULL) THEN
    RAISE EXCEPTION 'Historical attempts require guarded recovery and explicit ownership';
   END IF;
  END IF;
 END IF;
 IF EXISTS (SELECT 1 FROM "Learner".learner_free_course_historical_activities l
    JOIN "Learner".learner_free_courses e ON e.id=l.assignment_id
    WHERE (e.learner_id::text=candidate->>'learner_id' AND l.existing_free_component_ref=coalesce(candidate->>'free_component_ref',candidate->>'component_ref'))
       OR (e.learner_id::text=previous->>'learner_id' AND l.existing_free_component_ref=coalesce(previous->>'free_component_ref',previous->>'component_ref'))) THEN
   RAISE EXCEPTION 'Historical review-only evidence cannot be changed';
 END IF;
 IF TG_OP='DELETE' THEN RETURN OLD; END IF;
 RETURN NEW;
END $guard$;
CREATE TRIGGER historical_attempt_immutable BEFORE INSERT OR UPDATE OR DELETE
 ON "Learner".subject_activity_attempts FOR EACH ROW
 EXECUTE FUNCTION "Learner".guard_free_course_historical_review();
CREATE TRIGGER historical_summary_read_only BEFORE INSERT OR UPDATE OR DELETE
 ON "Learner".learner_free_course_progress FOR EACH ROW
 EXECUTE FUNCTION "Learner".guard_free_course_historical_review();
'''


def install(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        raise RuntimeError('Historical review requires PostgreSQL')
    schema_editor.execute(SQL)


class Migration(migrations.Migration):
    dependencies = [('learner_api', '0042_canonical_monthly_actual_invalidation')]
    operations = [migrations.RunPython(install, hints={'learner_schema_migration': True})]
