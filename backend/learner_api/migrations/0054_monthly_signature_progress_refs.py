"""Separate immutable reference provenance from original signed report bytes."""
from django.db import migrations

SQL = '''
CREATE TABLE "Learner".monthly_signature_progress_refs (
 signature_id bigint NOT NULL REFERENCES "Learner".learner_monthly_signatures(id) ON DELETE RESTRICT,
 source_signature_id bigint NOT NULL,
 original_progress_id bigint NOT NULL,
 canonical_progress_id bigint NOT NULL REFERENCES "Learner".learner_progress_entries(id) ON DELETE RESTRICT,
 verified_identity jsonb NOT NULL CHECK(jsonb_typeof(verified_identity)='object'),
 verified_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(signature_id,original_progress_id)
);
CREATE INDEX monthly_signature_progress_refs_canonical
 ON "Learner".monthly_signature_progress_refs(canonical_progress_id);
CREATE FUNCTION "Learner".guard_monthly_signature_progress_ref() RETURNS trigger
 LANGUAGE plpgsql SET search_path TO pg_catalog AS $body$
DECLARE signature_record record; progress_record record; expected jsonb;
BEGIN
 IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'Historical signature references are immutable'; END IF;
 SELECT * INTO STRICT signature_record FROM "Learner".learner_monthly_signatures WHERE id=NEW.signature_id;
 SELECT * INTO STRICT progress_record FROM "Learner".learner_progress_entries WHERE id=NEW.canonical_progress_id;
 IF signature_record.learner_id IS DISTINCT FROM progress_record.learner_id
    OR signature_record.review_confirmed IS NOT TRUE OR progress_record.deleted_at IS NOT NULL THEN
  RAISE EXCEPTION 'Historical signature reference owner mismatch';
 END IF;
 IF NOT EXISTS (SELECT 1 FROM jsonb_array_elements(signature_record.signature_data::jsonb->'rows') item
     WHERE item->>'progress_id'=NEW.original_progress_id::text) THEN
  RAISE EXCEPTION 'Reference is not in the original signature';
 END IF;
 IF coalesce(progress_record.source_system,'')<>'' AND coalesce(progress_record.source_activity_id,'')<>'' THEN
  expected := jsonb_build_object('source_system',progress_record.source_system,
   'source_activity_id',progress_record.source_activity_id,
   'source_attempt_key',coalesce(progress_record.source_attempt_key,''),'kind',coalesce(progress_record.kind,''));
 ELSE
  IF progress_record.submitted_at IS NULL OR
     (coalesce(progress_record.component_ref,'')='' AND coalesce(progress_record.quiz_ref,'')='') THEN
   RAISE EXCEPTION 'No canonical attempt identity';
  END IF;
  -- Compare timestamps as instants: PostgreSQL/Python serialize offsets differently.
  IF (NEW.verified_identity->>'submitted_at')::timestamptz IS DISTINCT FROM progress_record.submitted_at THEN
   RAISE EXCEPTION 'Canonical attempt timestamp mismatch';
  END IF;
  expected := jsonb_build_object('kind',coalesce(progress_record.kind,''),
   'time_tracking_session_ref',coalesce(progress_record.time_tracking_session_ref,''),
   'submitted_at',NEW.verified_identity->>'submitted_at',
   'module_ref',coalesce(progress_record.module_ref,''),'component_ref',coalesce(progress_record.component_ref,''),
   'quiz_ref',coalesce(progress_record.quiz_ref,''));
  IF coalesce(progress_record.time_tracking_session_ref,'')='' THEN
   IF NEW.original_progress_id<>NEW.canonical_progress_id THEN RAISE EXCEPTION 'Sessionless alias is not permitted'; END IF;
   expected := expected || jsonb_build_object('id',progress_record.id::text);
  END IF;
 END IF;
 IF expected IS DISTINCT FROM NEW.verified_identity THEN RAISE EXCEPTION 'Canonical identity mismatch'; END IF;
 RETURN NEW;
END $body$;
CREATE TRIGGER guard_monthly_signature_progress_ref BEFORE INSERT OR UPDATE OR DELETE
 ON "Learner".monthly_signature_progress_refs FOR EACH ROW
 EXECUTE FUNCTION "Learner".guard_monthly_signature_progress_ref();
CREATE FUNCTION "Learner".guard_restored_monthly_signature() RETURNS trigger
 LANGUAGE plpgsql SET search_path TO pg_catalog AS $body$
BEGIN
 IF EXISTS(SELECT 1 FROM "Learner".monthly_signature_progress_refs WHERE signature_id=OLD.id)
    AND (TG_OP='DELETE' OR NEW IS DISTINCT FROM OLD) THEN
  RAISE EXCEPTION 'An authenticated restored signature is immutable';
 END IF;
 IF TG_OP='DELETE' THEN RETURN OLD; END IF;
 RETURN NEW;
END $body$;
CREATE TRIGGER guard_restored_monthly_signature BEFORE UPDATE OR DELETE
 ON "Learner".learner_monthly_signatures FOR EACH ROW
 EXECUTE FUNCTION "Learner".guard_restored_monthly_signature();
'''


def install(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        raise RuntimeError('Historical signature references require PostgreSQL')
    schema_editor.execute(SQL)


class Migration(migrations.Migration):
    dependencies = [('learner_api', '0053_free_course_historical_actual_seconds')]
    operations = [migrations.RunPython(install, hints={'learner_schema_migration': True})]
