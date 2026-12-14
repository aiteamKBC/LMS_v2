"""FC-H03: empty credit authority; no policy seed, backfill or reader cutover."""
from django.db import migrations


SQL = r'''
CREATE TABLE curriculum.free_course_credit_policy_versions (
 id uuid PRIMARY KEY,
 free_course_ref text NOT NULL REFERENCES curriculum.free_courses(id) ON DELETE RESTRICT,
 version integer NOT NULL CHECK (version > 0),
 scope text NOT NULL CHECK (scope IN ('historical','native')),
 award_mode text NOT NULL CHECK (award_mode IN ('historical_import','no_award')),
 attempt_selection_rule text NOT NULL CHECK (btrim(attempt_selection_rule)<>''),
 acceptance_requirements jsonb NOT NULL CHECK (jsonb_typeof(acceptance_requirements)='object'),
 effective_scope jsonb NOT NULL CHECK (jsonb_typeof(effective_scope)='object'),
 approved_by text NOT NULL CHECK (btrim(approved_by)<>''),
 approved_at timestamptz NOT NULL,
 approval_ref text NOT NULL CHECK (btrim(approval_ref)<>''),
 CHECK (award_mode<>'historical_import' OR scope='historical'),
 UNIQUE (free_course_ref,version), UNIQUE(id,free_course_ref)
);
CREATE TABLE "Learner".free_course_credits (
 id uuid PRIMARY KEY,
 learner_id bigint NOT NULL REFERENCES "Learner".learners(id) ON DELETE RESTRICT,
 free_course_ref text NOT NULL REFERENCES curriculum.free_courses(id) ON DELETE RESTRICT,
 free_component_ref varchar REFERENCES curriculum.free_programme_components(id) ON DELETE RESTRICT,
 historical_component_ref varchar REFERENCES curriculum.historical_components(id) ON DELETE RESTRICT,
 credit_key text NOT NULL CHECK (btrim(credit_key)<>''),
 actual_seconds bigint CHECK (actual_seconds >= 0),
 duration_state text NOT NULL CHECK (duration_state IN ('unknown','known')),
 acceptance_status text NOT NULL CHECK (acceptance_status IN ('pending','accepted','rejected')),
 lifecycle_status text NOT NULL DEFAULT 'active' CHECK (lifecycle_status IN ('active','archived')),
 basis text NOT NULL CHECK (btrim(basis)<>''),
 policy_version_id uuid NOT NULL,
 occurred_at timestamptz,
 occurred_started_at timestamptz,
 occurred_ended_at timestamptz,
 decided_by text NOT NULL CHECK (btrim(decided_by)<>''),
 decided_at timestamptz NOT NULL,
 decision_reason text NOT NULL CHECK (btrim(decision_reason)<>''),
 version integer NOT NULL CHECK (version > 0),
 CHECK (num_nonnulls(free_component_ref,historical_component_ref)=1),
 CHECK ((actual_seconds IS NULL)=(duration_state='unknown')),
 CHECK (occurred_ended_at IS NULL OR occurred_started_at IS NULL OR occurred_ended_at>=occurred_started_at),
 FOREIGN KEY (policy_version_id,free_course_ref)
   REFERENCES curriculum.free_course_credit_policy_versions(id,free_course_ref) ON DELETE RESTRICT,
 UNIQUE (learner_id,credit_key), UNIQUE (id,learner_id)
);
CREATE INDEX free_credit_course_idx ON "Learner".free_course_credits(learner_id,free_course_ref);
CREATE INDEX free_credit_accepted_idx ON "Learner".free_course_credits(learner_id,free_course_ref)
 WHERE acceptance_status='accepted' AND lifecycle_status='active';
CREATE INDEX free_credit_native_idx ON "Learner".free_course_credits(free_component_ref);
CREATE INDEX free_credit_historical_idx ON "Learner".free_course_credits(historical_component_ref);
CREATE TABLE "Learner".free_course_credit_sources (
 id uuid PRIMARY KEY,
 credit_id uuid NOT NULL,
 learner_id bigint NOT NULL,
 namespace text NOT NULL CHECK (btrim(namespace)<>''),
 source_relation text NOT NULL CHECK (btrim(source_relation)<>''),
 source_key text NOT NULL CHECK (btrim(source_key)<>''),
 fingerprint text NOT NULL CHECK (btrim(fingerprint)<>''),
 evidence_role text NOT NULL CHECK (btrim(evidence_role)<>''),
 captured_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
 capture_ref text NOT NULL CHECK (btrim(capture_ref)<>''),
 progress_id bigint REFERENCES "Learner".learner_progress_entries(id) ON DELETE RESTRICT,
 activity_source_id bigint REFERENCES "Learner".learner_activity_sources(id) ON DELETE RESTRICT,
 attempt_id uuid REFERENCES "Learner".subject_activity_attempts(id) ON DELETE RESTRICT,
 FOREIGN KEY (credit_id,learner_id) REFERENCES "Learner".free_course_credits(id,learner_id) ON DELETE RESTRICT,
 UNIQUE (namespace,source_relation,source_key),
 UNIQUE (progress_id), UNIQUE (activity_source_id), UNIQUE (attempt_id)
);
CREATE INDEX free_credit_source_credit_idx ON "Learner".free_course_credit_sources(credit_id);
CREATE TABLE "Learner".free_course_credit_revisions (
 id uuid PRIMARY KEY,
 credit_id uuid NOT NULL,
 learner_id bigint NOT NULL,
 command_key text NOT NULL CHECK (btrim(command_key)<>''),
 request_hash text NOT NULL CHECK (length(request_hash)=64),
 operation text NOT NULL CHECK (operation IN ('import','correct','decide','archive','propose','approve_proposal','reject_proposal')),
 applied boolean NOT NULL,
 before_version integer NOT NULL CHECK (before_version >= 0),
 after_version integer NOT NULL,
 actor_ref text NOT NULL CHECK (btrim(actor_ref)<>''),
 reason text NOT NULL CHECK (btrim(reason)<>''),
 recorded_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
 before_state jsonb,
 after_state jsonb NOT NULL,
 proposed_state jsonb,
 proposal_id uuid REFERENCES "Learner".free_course_credit_revisions(id) ON DELETE RESTRICT,
 FOREIGN KEY (credit_id,learner_id) REFERENCES "Learner".free_course_credits(id,learner_id) ON DELETE RESTRICT,
 CHECK (after_version=before_version+CASE WHEN applied THEN 1 ELSE 0 END),
 UNIQUE(learner_id,command_key), UNIQUE(proposal_id)
);
CREATE UNIQUE INDEX free_credit_revision_version_idx ON "Learner".free_course_credit_revisions(credit_id,after_version) WHERE applied;
CREATE INDEX free_credit_revision_history_idx ON "Learner".free_course_credit_revisions(credit_id,recorded_at,id);

CREATE FUNCTION "Learner".free_credit_immutable() RETURNS trigger LANGUAGE plpgsql AS $body$
BEGIN RAISE EXCEPTION 'Free Course credit history and identity cannot be deleted or rewritten'; END $body$;
CREATE TRIGGER free_credit_policy_immutable BEFORE UPDATE OR DELETE ON curriculum.free_course_credit_policy_versions
 FOR EACH ROW EXECUTE FUNCTION "Learner".free_credit_immutable();
CREATE TRIGGER free_credit_source_immutable BEFORE UPDATE OR DELETE ON "Learner".free_course_credit_sources
 FOR EACH ROW EXECUTE FUNCTION "Learner".free_credit_immutable();
CREATE TRIGGER free_credit_revision_immutable BEFORE UPDATE OR DELETE ON "Learner".free_course_credit_revisions
 FOR EACH ROW EXECUTE FUNCTION "Learner".free_credit_immutable();
CREATE TRIGGER free_credit_no_delete BEFORE DELETE ON "Learner".free_course_credits
 FOR EACH ROW EXECUTE FUNCTION "Learner".free_credit_immutable();

CREATE FUNCTION "Learner".free_credit_owner_guard() RETURNS trigger LANGUAGE plpgsql AS $body$
BEGIN
 IF TG_OP='UPDATE' AND (ROW(NEW.id,NEW.learner_id,NEW.free_course_ref,NEW.free_component_ref,
    NEW.historical_component_ref,NEW.credit_key,NEW.occurred_at,NEW.occurred_started_at,NEW.occurred_ended_at,NEW.policy_version_id)
    IS DISTINCT FROM ROW(OLD.id,OLD.learner_id,OLD.free_course_ref,OLD.free_component_ref,
    OLD.historical_component_ref,OLD.credit_key,OLD.occurred_at,OLD.occurred_started_at,OLD.occurred_ended_at,OLD.policy_version_id)
    OR NEW.version<>OLD.version+1) THEN
   RAISE EXCEPTION 'Immutable credit identity or stale version';
 END IF;
 IF TG_OP='INSERT' THEN
   PERFORM 1 FROM "Learner".learner_free_courses a
     WHERE a.learner_id=NEW.learner_id AND a.free_course_ref=NEW.free_course_ref FOR SHARE;
   IF NOT FOUND THEN RAISE EXCEPTION 'Free Course assignment required'; END IF;
 END IF;
 IF NEW.free_component_ref IS NOT NULL THEN
   PERFORM 1 FROM curriculum.free_programme_components c JOIN curriculum.free_course_weeks w ON w.id=c.free_module_id
     WHERE c.id=NEW.free_component_ref AND w.course_id=NEW.free_course_ref FOR SHARE OF c,w;
 ELSE
   PERFORM 1 FROM "Learner".learner_free_course_historical_activities h
     JOIN "Learner".learner_free_courses a ON a.id=h.assignment_id
     WHERE h.historical_component_ref=NEW.historical_component_ref AND a.learner_id=NEW.learner_id
       AND a.free_course_ref=NEW.free_course_ref FOR SHARE OF h,a;
 END IF;
 IF NOT FOUND THEN RAISE EXCEPTION 'Credit activity belongs to another learner or course'; END IF;
 IF NEW.acceptance_status='accepted' AND NOT EXISTS (
   SELECT 1 FROM curriculum.free_course_credit_policy_versions p WHERE p.id=NEW.policy_version_id
    AND p.scope='historical' AND p.award_mode='historical_import') THEN
   RAISE EXCEPTION 'No approved award policy';
 END IF;
 RETURN NEW;
END $body$;
CREATE TRIGGER free_credit_owner BEFORE INSERT OR UPDATE ON "Learner".free_course_credits
 FOR EACH ROW EXECUTE FUNCTION "Learner".free_credit_owner_guard();

CREATE FUNCTION "Learner".free_credit_source_guard() RETURNS trigger LANGUAGE plpgsql AS $body$
DECLARE c "Learner".free_course_credits; p "Learner".learner_progress_entries; linked bigint;
BEGIN
 SELECT * INTO STRICT c FROM "Learner".free_course_credits WHERE id=NEW.credit_id;
 IF NEW.attempt_id IS NOT NULL THEN
   SELECT source_activity_fk INTO linked FROM "Learner".subject_activity_attempts WHERE id=NEW.attempt_id FOR SHARE;
   IF linked IS NOT NULL THEN
     IF NEW.activity_source_id IS NOT NULL AND NEW.activity_source_id<>linked THEN
       RAISE EXCEPTION 'Attempt/source lineage mismatch'; END IF;
     NEW.activity_source_id := linked;
   END IF;
 END IF;
 IF NEW.activity_source_id IS NOT NULL THEN
   SELECT canonical_progress_id INTO linked FROM "Learner".learner_activity_sources
     WHERE id=NEW.activity_source_id FOR SHARE;
   IF linked IS NULL OR (NEW.progress_id IS NOT NULL AND NEW.progress_id<>linked) THEN
     RAISE EXCEPTION 'Source requires matching canonical Progress evidence'; END IF;
   NEW.progress_id := linked;
 END IF;
 IF NEW.progress_id IS NOT NULL THEN
   SELECT * INTO STRICT p FROM "Learner".learner_progress_entries WHERE id=NEW.progress_id FOR SHARE;
   IF p.learner_id<>c.learner_id OR p.free_course_ref IS DISTINCT FROM c.free_course_ref
      OR p.free_component_ref IS DISTINCT FROM c.free_component_ref OR c.historical_component_ref IS NOT NULL THEN
     RAISE EXCEPTION 'Progress evidence ownership mismatch';
   END IF;
 END IF;
 IF NEW.activity_source_id IS NOT NULL THEN
   PERFORM 1 FROM "Learner".learner_activity_sources s
    JOIN "Learner".learner_progress_entries evidence ON evidence.id=s.canonical_progress_id
    WHERE s.id=NEW.activity_source_id AND s.learner_id=c.learner_id AND evidence.learner_id=c.learner_id
     AND evidence.free_course_ref=c.free_course_ref AND evidence.free_component_ref=c.free_component_ref
     AND (NEW.progress_id IS NULL OR evidence.id=NEW.progress_id) FOR SHARE OF s,evidence;
   IF NOT FOUND THEN RAISE EXCEPTION 'Source evidence ownership mismatch'; END IF;
 END IF;
 IF NEW.attempt_id IS NOT NULL THEN
   PERFORM 1 FROM "Learner".subject_activity_attempts a WHERE a.id=NEW.attempt_id AND a.learner_id=c.learner_id
     AND ((c.free_component_ref IS NOT NULL AND a.free_component_ref=c.free_component_ref)
       OR (c.historical_component_ref IS NOT NULL AND a.historical_component_ref=c.historical_component_ref)) FOR SHARE;
   IF NOT FOUND THEN RAISE EXCEPTION 'Attempt evidence ownership mismatch'; END IF;
 END IF;
 RETURN NEW;
END $body$;
CREATE TRIGGER free_credit_source_owner BEFORE INSERT ON "Learner".free_course_credit_sources
 FOR EACH ROW EXECUTE FUNCTION "Learner".free_credit_source_guard();

CREATE FUNCTION "Learner".free_credit_audit_guard() RETURNS trigger LANGUAGE plpgsql AS $body$
BEGIN
 IF NOT EXISTS (SELECT 1 FROM "Learner".free_course_credit_revisions r WHERE r.credit_id=NEW.id
   AND r.applied AND r.after_version=NEW.version AND r.after_state=to_jsonb(NEW)
   AND r.before_version=CASE WHEN TG_OP='INSERT' THEN 0 ELSE OLD.version END
   AND r.before_state IS NOT DISTINCT FROM CASE WHEN TG_OP='INSERT' THEN NULL ELSE to_jsonb(OLD) END) THEN
   RAISE EXCEPTION 'Credit change requires an exact audited revision';
 END IF;
 IF NOT EXISTS (SELECT 1 FROM "Learner".free_course_credit_sources s WHERE s.credit_id=NEW.id) THEN
   RAISE EXCEPTION 'Credit requires durable provenance';
 END IF;
 RETURN NULL;
END $body$;
CREATE CONSTRAINT TRIGGER free_credit_audited AFTER INSERT OR UPDATE ON "Learner".free_course_credits
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION "Learner".free_credit_audit_guard();

-- Only identity changes that would invalidate existing credits are blocked.
-- Archive/display/expected-hours changes and unrelated reporting triggers are untouched.
CREATE FUNCTION "Learner".free_credit_parent_guard() RETURNS trigger LANGUAGE plpgsql AS $body$
BEGIN
 IF TG_TABLE_NAME='free_programme_components' THEN
   IF NEW.free_module_id IS DISTINCT FROM OLD.free_module_id AND EXISTS (SELECT 1 FROM "Learner".free_course_credits WHERE free_component_ref=OLD.id) THEN
     RAISE EXCEPTION 'Credited component cannot be reparented'; END IF;
 ELSIF TG_TABLE_NAME='free_course_weeks' THEN
   IF NEW.course_id IS DISTINCT FROM OLD.course_id AND EXISTS (SELECT 1 FROM "Learner".free_course_credits c JOIN curriculum.free_programme_components a
       ON a.id=c.free_component_ref WHERE a.free_module_id=OLD.id) THEN
     RAISE EXCEPTION 'Credited week cannot be reparented'; END IF;
 ELSIF TG_TABLE_NAME='learner_free_courses' THEN
   IF ROW(NEW.learner_id,NEW.free_course_ref) IS DISTINCT FROM ROW(OLD.learner_id,OLD.free_course_ref)
     AND EXISTS (SELECT 1 FROM "Learner".free_course_credits WHERE learner_id=OLD.learner_id AND free_course_ref=OLD.free_course_ref) THEN
     RAISE EXCEPTION 'Credited assignment cannot be reassigned'; END IF;
 ELSIF TG_TABLE_NAME='learner_free_course_historical_activities' THEN
   IF EXISTS (SELECT 1 FROM "Learner".free_course_credits c JOIN "Learner".learner_free_courses a
     ON a.learner_id=c.learner_id AND a.free_course_ref=c.free_course_ref
     WHERE a.id=OLD.assignment_id AND c.historical_component_ref=OLD.historical_component_ref)
     AND (TG_OP='DELETE' OR ROW(NEW.assignment_id,NEW.historical_component_ref)
         IS DISTINCT FROM ROW(OLD.assignment_id,OLD.historical_component_ref)) THEN
     RAISE EXCEPTION 'Credited historical membership is immutable'; END IF;
 END IF;
 IF TG_OP='DELETE' THEN RETURN OLD; END IF;
 RETURN NEW;
END $body$;
CREATE TRIGGER free_credit_component_parent BEFORE UPDATE OF free_module_id ON curriculum.free_programme_components
 FOR EACH ROW EXECUTE FUNCTION "Learner".free_credit_parent_guard();
CREATE TRIGGER free_credit_week_parent BEFORE UPDATE OF course_id ON curriculum.free_course_weeks
 FOR EACH ROW EXECUTE FUNCTION "Learner".free_credit_parent_guard();
CREATE TRIGGER free_credit_assignment_parent BEFORE UPDATE OF learner_id,free_course_ref ON "Learner".learner_free_courses
 FOR EACH ROW EXECUTE FUNCTION "Learner".free_credit_parent_guard();
CREATE TRIGGER free_credit_history_parent BEFORE UPDATE OR DELETE ON "Learner".learner_free_course_historical_activities
 FOR EACH ROW EXECUTE FUNCTION "Learner".free_credit_parent_guard();

CREATE FUNCTION "Learner".free_credit_evidence_identity_guard() RETURNS trigger LANGUAGE plpgsql AS $body$
DECLARE used boolean; fields text[];
BEGIN
 IF TG_TABLE_NAME='learner_progress_entries' THEN
   SELECT EXISTS(SELECT 1 FROM "Learner".free_course_credit_sources WHERE progress_id=OLD.id) INTO used;
   fields := ARRAY['learner_id','free_course_ref','free_component_ref'];
 ELSIF TG_TABLE_NAME='learner_activity_sources' THEN
   SELECT EXISTS(SELECT 1 FROM "Learner".free_course_credit_sources WHERE activity_source_id=OLD.id) INTO used;
   fields := ARRAY['learner_id','canonical_progress_id'];
 ELSE
   SELECT EXISTS(SELECT 1 FROM "Learner".free_course_credit_sources WHERE attempt_id=OLD.id) INTO used;
   fields := ARRAY['learner_id','free_component_ref','historical_component_ref','source_activity_fk'];
 END IF;
 IF used AND EXISTS(SELECT 1 FROM unnest(fields) k WHERE to_jsonb(OLD)->k IS DISTINCT FROM to_jsonb(NEW)->k) THEN
   RAISE EXCEPTION 'Credited evidence ownership is immutable'; END IF;
 RETURN NEW;
END $body$;
CREATE TRIGGER free_credit_progress_identity BEFORE UPDATE OF learner_id,free_course_ref,free_component_ref ON "Learner".learner_progress_entries
 FOR EACH ROW EXECUTE FUNCTION "Learner".free_credit_evidence_identity_guard();
CREATE TRIGGER free_credit_activity_source_identity BEFORE UPDATE OF learner_id,canonical_progress_id ON "Learner".learner_activity_sources
 FOR EACH ROW EXECUTE FUNCTION "Learner".free_credit_evidence_identity_guard();
CREATE TRIGGER free_credit_attempt_identity BEFORE UPDATE OF learner_id,free_component_ref,historical_component_ref,source_activity_fk ON "Learner".subject_activity_attempts
 FOR EACH ROW EXECUTE FUNCTION "Learner".free_credit_evidence_identity_guard();
'''


def install(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        raise RuntimeError('Free Course credit infrastructure requires PostgreSQL')
    schema_editor.execute(SQL)


class Migration(migrations.Migration):
    dependencies = [('learner_api', '0043_free_course_historical_review')]
    operations = [migrations.RunPython(install, hints={'learner_schema_migration': True})]
