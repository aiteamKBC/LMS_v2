-- AI-08.03: reviewable, derived-only DDL. Requires PostgreSQL >=16 and pgvector.
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_extension WHERE extname='vector') THEN
    RAISE EXCEPTION 'Install approved pgvector before the Studio knowledge migration';
  END IF;
END $$;
CREATE SCHEMA studio_knowledge;
REVOKE ALL ON SCHEMA studio_knowledge FROM PUBLIC;

CREATE FUNCTION studio_knowledge.source_revision(mid text,wid text,cid text)
RETURNS bytea LANGUAGE sql STABLE AS $$
 SELECT sha256(convert_to(jsonb_build_array(m.module_catalogue_id,w.id,c.id,
   m.deleted_at,m.deleted_via_parent,w.deleted_at,w.deleted_via_parent,
   CASE WHEN cid IS NULL THEN jsonb_build_array(w.title,w.summary,w.learning_outcomes,
     (SELECT jsonb_build_array(p.points_json,p.revision) FROM curriculum.web_week_points p
       WHERE p.module_id=mid AND p.week_id=wid))
   ELSE jsonb_build_array(c.type,c.title,c.deleted_at,c.deleted_via_parent,c.description,c.settings_json) END)::text,'UTF8'))
 FROM curriculum.modules m JOIN curriculum.weeks w ON w.module_catalogue_id=m.module_catalogue_id
 LEFT JOIN curriculum.components c ON c.id=cid AND c.week_id=w.id AND c.module_catalogue_id=m.module_catalogue_id
 WHERE m.module_catalogue_id=mid AND w.id=wid AND (cid IS NULL OR c.id IS NOT NULL)
$$;

CREATE TABLE studio_knowledge.documents (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(), environment_namespace text NOT NULL CHECK (environment_namespace<>''),
 resolver_kind text NOT NULL CHECK (resolver_kind IN ('inline','curriculum_upload')),
 canonical_key text NOT NULL CHECK (canonical_key<>''), created_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(environment_namespace,resolver_kind,canonical_key)
);
CREATE TABLE studio_knowledge.document_versions (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(), document_id uuid NOT NULL REFERENCES studio_knowledge.documents(id),
 raw_sha256 bytea NOT NULL CHECK(octet_length(raw_sha256)=32), media_type text NOT NULL,
 byte_length bigint NOT NULL CHECK(byte_length>=0), storage_stamp text,
 source_revision bytea NOT NULL CHECK(octet_length(source_revision)=32), verified_at timestamptz NOT NULL DEFAULT now(),
 current_extraction_id uuid, UNIQUE(document_id,raw_sha256), UNIQUE(id,document_id), UNIQUE(id,raw_sha256)
);
CREATE TABLE studio_knowledge.extractions (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(), raw_sha256 bytea NOT NULL CHECK(octet_length(raw_sha256)=32),
 extractor_version text NOT NULL, normalizer_version text NOT NULL, chunker_version text NOT NULL,
 recipe_sha256 bytea NOT NULL CHECK(octet_length(recipe_sha256)=32),
 extracted_text_sha256 bytea CHECK(octet_length(extracted_text_sha256)=32),
 state text NOT NULL CHECK(state IN ('pending','extracting','needs_review','ready','failed','superseded')),
 coverage jsonb NOT NULL DEFAULT '{}', created_at timestamptz NOT NULL DEFAULT now(), completed_at timestamptz,
 UNIQUE(raw_sha256,recipe_sha256), UNIQUE(id,raw_sha256)
);
ALTER TABLE studio_knowledge.document_versions ADD CONSTRAINT version_extraction_fk
 FOREIGN KEY(current_extraction_id,raw_sha256) REFERENCES studio_knowledge.extractions(id,raw_sha256);
CREATE TABLE studio_knowledge.source_associations (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 module_id text NOT NULL REFERENCES curriculum.modules(module_catalogue_id) ON DELETE CASCADE,
 week_id text NOT NULL, component_id text REFERENCES curriculum.components(id) ON DELETE CASCADE,
 source_kind text NOT NULL CHECK(source_kind IN ('field','weekly_introduction','learning_outcomes','point','file')),
 field_locator text NOT NULL, member_component_ids text[] NOT NULL DEFAULT '{}',
 document_id uuid NOT NULL REFERENCES studio_knowledge.documents(id), current_version_id uuid,
 current_extraction_id uuid REFERENCES studio_knowledge.extractions(id),
 canonical_revision_sha256 bytea NOT NULL CHECK(octet_length(canonical_revision_sha256)=32),
 indexed_revision_sha256 bytea CHECK(octet_length(indexed_revision_sha256)=32), storage_stamp text,
 scope_manifest jsonb NOT NULL DEFAULT '{}', scope_manifest_sha256 bytea CHECK(octet_length(scope_manifest_sha256)=32),
 local_index_state text NOT NULL DEFAULT 'pending' CHECK(local_index_state IN ('pending','approved','denied')),
 external_processing_state text NOT NULL DEFAULT 'pending' CHECK(external_processing_state IN ('pending','approved','denied')),
 approval_ref text, state text NOT NULL DEFAULT 'stale' CHECK(state IN ('current','stale','withdrawn','quarantined')),
 observed_at timestamptz NOT NULL DEFAULT now(), invalidated_at timestamptz, last_seen_scan uuid NOT NULL,
 FOREIGN KEY(week_id,module_id) REFERENCES curriculum.weeks(id,module_catalogue_id) ON DELETE CASCADE,
 FOREIGN KEY(current_version_id,document_id) REFERENCES studio_knowledge.document_versions(id,document_id),
 UNIQUE NULLS NOT DISTINCT(module_id,week_id,component_id,source_kind,field_locator,document_id),
 CHECK((source_kind IN ('field','file') AND component_id IS NOT NULL)
    OR (source_kind IN ('weekly_introduction','learning_outcomes','point') AND component_id IS NULL)),
 CHECK(local_index_state<>'approved' OR (approval_ref IS NOT NULL AND scope_manifest_sha256 IS NOT NULL)),
 CHECK(state<>'current' OR (current_version_id IS NOT NULL AND current_extraction_id IS NOT NULL
   AND indexed_revision_sha256 IS NOT NULL AND indexed_revision_sha256=canonical_revision_sha256))
);
CREATE TABLE studio_knowledge.chunk_texts (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(), text_sha256 bytea NOT NULL UNIQUE CHECK(octet_length(text_sha256)=32),
 text text NOT NULL CHECK(length(text)>0), tokenizer_version text NOT NULL, token_count integer NOT NULL CHECK(token_count>0),
 language text NOT NULL DEFAULT 'und',
 tsv_simple tsvector GENERATED ALWAYS AS (to_tsvector('simple'::regconfig,text)) STORED,
 tsv_english tsvector GENERATED ALWAYS AS (to_tsvector('english'::regconfig,text)) STORED,
 created_at timestamptz NOT NULL DEFAULT now(), CHECK(text_sha256=sha256(convert_to(text,'UTF8'))), UNIQUE(id,text_sha256)
);
CREATE TABLE studio_knowledge.chunk_occurrences (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(), extraction_id uuid NOT NULL REFERENCES studio_knowledge.extractions(id) ON DELETE CASCADE,
 chunk_text_id uuid NOT NULL REFERENCES studio_knowledge.chunk_texts(id),
 stable_occurrence_sha256 bytea NOT NULL UNIQUE CHECK(octet_length(stable_occurrence_sha256)=32),
 ordinal integer NOT NULL CHECK(ordinal>=0), locator_kind text NOT NULL CHECK(locator_kind IN ('pdf_page','slide','field')),
 page_start integer, page_end integer, section_path text NOT NULL,
 char_start integer NOT NULL CHECK(char_start>=0), char_end integer NOT NULL CHECK(char_end>char_start),
 printed_label text, reference_status text NOT NULL CHECK(reference_status IN ('verified_physical','verified_section')),
 coverage_state text NOT NULL DEFAULT 'text' CHECK(coverage_state='text'), created_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(extraction_id,ordinal), CHECK((locator_kind='field' AND page_start IS NULL AND page_end IS NULL)
   OR (locator_kind IN ('pdf_page','slide') AND page_start IS NOT NULL AND page_end IS NOT NULL AND page_start>0 AND page_end>=page_start))
);
CREATE TABLE studio_knowledge.embedding_profiles (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(), provider text NOT NULL CHECK(provider IN ('openai','mock')),
 model text NOT NULL, model_revision text NOT NULL CHECK(model_revision<>''),
 dimensions integer NOT NULL CHECK(dimensions IN (256,512,1024,1536)),
 input_recipe_sha256 bytea NOT NULL CHECK(octet_length(input_recipe_sha256)=32),
 distance_metric text NOT NULL DEFAULT 'cosine' CHECK(distance_metric='cosine'),
 state text NOT NULL CHECK(state IN ('candidate','active','retired')), created_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(provider,model,model_revision,dimensions,input_recipe_sha256), UNIQUE(id,dimensions)
);
CREATE TABLE studio_knowledge.embeddings (
 chunk_text_id uuid NOT NULL REFERENCES studio_knowledge.chunk_texts(id),
 profile_id uuid NOT NULL, dimensions integer NOT NULL, input_sha256 bytea NOT NULL CHECK(octet_length(input_sha256)=32),
 vector vector NOT NULL, input_tokens integer NOT NULL CHECK(input_tokens>0), created_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(chunk_text_id,profile_id), UNIQUE(profile_id,input_sha256),
 FOREIGN KEY(profile_id,dimensions) REFERENCES studio_knowledge.embedding_profiles(id,dimensions),
 FOREIGN KEY(chunk_text_id,input_sha256) REFERENCES studio_knowledge.chunk_texts(id,text_sha256),
 CHECK(vector_dims(vector)=dimensions AND abs(vector_norm(vector)-1.0)<0.001)
);
CREATE FUNCTION studio_knowledge.immutable_profile() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF (NEW.provider,NEW.model,NEW.model_revision,NEW.dimensions,NEW.input_recipe_sha256,NEW.distance_metric)
   IS DISTINCT FROM (OLD.provider,OLD.model,OLD.model_revision,OLD.dimensions,OLD.input_recipe_sha256,OLD.distance_metric) THEN
   RAISE EXCEPTION 'Embedding identity is immutable; create a new profile generation';
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER studio_profile_identity BEFORE UPDATE ON studio_knowledge.embedding_profiles
 FOR EACH ROW EXECUTE FUNCTION studio_knowledge.immutable_profile();
CREATE TABLE studio_knowledge.index_jobs (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(), job_key_sha256 bytea NOT NULL UNIQUE CHECK(octet_length(job_key_sha256)=32),
 source_association_id uuid NOT NULL REFERENCES studio_knowledge.source_associations(id) ON DELETE CASCADE,
 document_version_id uuid REFERENCES studio_knowledge.document_versions(id),
 recipe_sha256 bytea NOT NULL CHECK(octet_length(recipe_sha256)=32),
 profile_id uuid REFERENCES studio_knowledge.embedding_profiles(id), stage text NOT NULL DEFAULT 'discover',
 state text NOT NULL DEFAULT 'queued' CHECK(state IN ('queued','running','retry','needs_review','complete','dead')),
 attempts integer NOT NULL DEFAULT 0 CHECK(attempts>=0), max_attempts integer NOT NULL DEFAULT 8 CHECK(max_attempts>0),
 next_attempt_at timestamptz NOT NULL DEFAULT now(), lease_id uuid, lease_expires_at timestamptz, heartbeat_at timestamptz,
 expected_source_revision bytea NOT NULL CHECK(octet_length(expected_source_revision)=32),
 checkpoint jsonb NOT NULL DEFAULT '{}', last_error_code text,
 created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
 CHECK((state='running' AND lease_id IS NOT NULL AND lease_expires_at IS NOT NULL)
    OR (state<>'running' AND lease_id IS NULL AND lease_expires_at IS NULL))
);
CREATE INDEX studio_source_scope ON studio_knowledge.source_associations(module_id,week_id,component_id)
 WHERE state='current' AND local_index_state='approved';
CREATE INDEX studio_source_document ON studio_knowledge.source_associations(document_id,current_version_id);
CREATE INDEX studio_version_recent ON studio_knowledge.document_versions(document_id,verified_at DESC);
CREATE INDEX studio_occurrence_text ON studio_knowledge.chunk_occurrences(chunk_text_id,extraction_id);
CREATE INDEX studio_occurrence_page ON studio_knowledge.chunk_occurrences(extraction_id,page_start,page_end);
CREATE INDEX studio_chunk_fts ON studio_knowledge.chunk_texts USING gin(tsv_english);
CREATE INDEX studio_chunk_simple_fts ON studio_knowledge.chunk_texts USING gin(tsv_simple);
CREATE INDEX studio_jobs_due ON studio_knowledge.index_jobs(next_attempt_at,id) WHERE state IN ('queued','retry');
CREATE INDEX studio_jobs_expired ON studio_knowledge.index_jobs(lease_expires_at) WHERE state='running';
REVOKE ALL ON ALL TABLES IN SCHEMA studio_knowledge FROM PUBLIC;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA studio_knowledge FROM PUBLIC;
