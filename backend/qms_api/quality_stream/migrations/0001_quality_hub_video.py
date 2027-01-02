"""PostgreSQL DDL owned solely by the Quality Hub stream extension.

Executed using quality_stream_schema, with a verified target, state and history.
No global migrate dependency. No schema creation or implicit backfills.
"""
from django.db import migrations

BASE = (
    '_quality_hub_namespace',
    'auth_group',
    'auth_group_permissions',
    'auth_permission',
    'django_content_type',
    'django_migrations',
    'django_session',
    'quality_actionplan',
    'quality_auditevent',
    'quality_changerequest',
    'quality_coachqualityassignment',
    'quality_correctiveticket',
    'quality_internalfinding',
    'quality_iqaassignmentevent',
    'quality_iqamomentanalysis',
    'quality_iqamomentdecision',
    'quality_iqareviewwork',
    'quality_loginattempt',
    'quality_planmilestone',
    'quality_qualityreview',
    'quality_qualityreviewversion',
    'quality_reviewrubric',
    'quality_teachinganalysis',
    'quality_user',
    'quality_user_groups',
    'quality_user_user_permissions',
    'quality_userrole',
)
TABLES = (
    'quality_person',
    'quality_programme',
    'quality_interaction',
    'quality_session',
    'quality_recording',
    'quality_transcript',
    'quality_transcriptsegment',
    'quality_criterion',
    'quality_analysis',
    'quality_criterionresult',
    'quality_evidencequote',
    'quality_videoclip',
    'quality_moment',
    'quality_streamvideo',
)
FUNCTIONS = (
    'qh_core_check_segment',
    'qh_core_fixed_source',
    'qh_ev_check_source',
    'qh_ev_check_access',
    'qh_stream_category',
    'qh_stream_guard',
)
TRIGGERS = (
    'qh_segment_range',
    'qh_recording_revision',
    'qh_transcript_revision',
    'qh_segment_revision',
    'qh_ev_source',
    'qh_ev_ready',
    'qh_stream_transition',
)

FORWARD = r"""
CREATE TABLE quality_hub.quality_person (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid UNIQUE REFERENCES quality_hub.quality_user(id) ON DELETE RESTRICT,
    display_label varchar(200),
    status text NOT NULL DEFAULT 'active' CHECK (status IN ('active','restricted','redacted')),
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK (status <> 'redacted' OR (display_label IS NULL AND user_id IS NULL))
);

CREATE TABLE quality_hub.quality_programme (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    source_system varchar(40) NOT NULL CHECK (source_system ~ '^[a-z][a-z0-9_]*$'),
    source_key varchar(200) NOT NULL CHECK (btrim(source_key) <> ''),
    title varchar(255) NOT NULL CHECK (btrim(title) <> ''),
    active boolean NOT NULL DEFAULT true,
    UNIQUE (source_system,source_key)
);

CREATE TABLE quality_hub.quality_interaction (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    kind text NOT NULL CHECK (kind IN ('session','call','event')),
    source_system varchar(40) NOT NULL CHECK (source_system ~ '^[a-z][a-z0-9_]*$'),
    source_key varchar(255) NOT NULL CHECK (btrim(source_key) <> ''),
    starts_at timestamptz NOT NULL,
    ends_at timestamptz,
    CHECK (ends_at IS NULL OR ends_at >= starts_at),
    UNIQUE (source_system,source_key),
    UNIQUE (id,kind)
);
CREATE INDEX qh_interaction_kind_time ON quality_hub.quality_interaction(kind,starts_at DESC,id);

-- Preserve source IDs independently of newly assigned local UUIDs.
CREATE TABLE quality_hub.quality_session (
    id uuid PRIMARY KEY,
    kind text GENERATED ALWAYS AS ('session'::text) STORED,
    session_type varchar(40) NOT NULL CHECK (btrim(session_type) <> ''),
    programme_id uuid REFERENCES quality_hub.quality_programme(id),
    source_session_id uuid UNIQUE,
    occurrence_id varchar(160) UNIQUE CHECK (btrim(occurrence_id) <> ''),
    iqa_work_session_id uuid UNIQUE REFERENCES quality_hub.quality_iqareviewwork(session_id),
    CHECK (iqa_work_session_id IS NULL OR iqa_work_session_id IS NOT DISTINCT FROM source_session_id),
    UNIQUE (id,source_session_id),
    UNIQUE (id,occurrence_id),
    FOREIGN KEY(id,kind) REFERENCES quality_hub.quality_interaction(id,kind)
);
CREATE INDEX qh_session_interaction ON quality_hub.quality_session(id,kind);
CREATE INDEX qh_session_programme_type ON quality_hub.quality_session(programme_id,session_type);

CREATE TABLE quality_hub.quality_recording (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    interaction_id uuid NOT NULL REFERENCES quality_hub.quality_interaction(id),
    provider varchar(40) NOT NULL CHECK (provider ~ '^[a-z][a-z0-9_]*$'),
    object_key varchar(512) NOT NULL CHECK (btrim(object_key)<>'' AND object_key !~ '://|[?#]'),
    source_version varchar(128) NOT NULL CHECK (btrim(source_version) <> ''),
    duration_ms bigint NOT NULL CHECK (duration_ms > 0),
    access_state text NOT NULL DEFAULT 'pending' CHECK (access_state IN ('pending','verified','revoked','deleted')),
    checked_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK (access_state='pending' OR checked_at IS NOT NULL),
    UNIQUE (provider,object_key,source_version),
    UNIQUE (id,interaction_id,duration_ms),
    UNIQUE (id,interaction_id)
);
CREATE INDEX qh_recording_interaction ON quality_hub.quality_recording(interaction_id,created_at DESC);

CREATE TABLE quality_hub.quality_transcript (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    interaction_id uuid NOT NULL REFERENCES quality_hub.quality_interaction(id),
    recording_id uuid,
    source_system varchar(40) NOT NULL CHECK (source_system ~ '^[a-z][a-z0-9_]*$'),
    source_key varchar(255) NOT NULL CHECK (btrim(source_key) <> ''),
    revision integer NOT NULL CHECK (revision > 0),
    fingerprint varchar(128) NOT NULL CHECK (btrim(fingerprint)<>''),
    language varchar(24),
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (recording_id,interaction_id) REFERENCES quality_hub.quality_recording(id,interaction_id),
    UNIQUE (source_system,source_key,revision),
    UNIQUE (source_system,source_key,fingerprint),
    UNIQUE (id,interaction_id),
    UNIQUE (id,recording_id,interaction_id)
);
CREATE INDEX qh_transcript_interaction ON quality_hub.quality_transcript(interaction_id,created_at DESC);
CREATE INDEX qh_transcript_recording ON quality_hub.quality_transcript(recording_id,interaction_id);

CREATE TABLE quality_hub.quality_transcriptsegment (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    transcript_id uuid NOT NULL REFERENCES quality_hub.quality_transcript(id),
    ordinal integer NOT NULL CHECK (ordinal>=0),
    speaker_person_id uuid REFERENCES quality_hub.quality_person(id),
    speaker_key varchar(120),
    start_ms bigint NOT NULL CHECK (start_ms>=0),
    end_ms bigint NOT NULL CHECK (end_ms>start_ms),
    body text NOT NULL CHECK (btrim(body)<>''),
    UNIQUE (transcript_id,ordinal),
    UNIQUE (id,transcript_id,start_ms,end_ms)
);
CREATE INDEX qh_segment_speaker ON quality_hub.quality_transcriptsegment(speaker_person_id);
CREATE INDEX qh_segment_time ON quality_hub.quality_transcriptsegment(transcript_id,start_ms,ordinal);

-- Keep source revisions stable once imported. Append corrections as a new version.
CREATE FUNCTION quality_hub.qh_core_check_segment() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $check$
DECLARE max_ms bigint;
BEGIN
    SELECT r.duration_ms INTO max_ms FROM quality_hub.quality_transcript t
    JOIN quality_hub.quality_recording r ON r.id=t.recording_id
    WHERE t.id=NEW.transcript_id;
    IF max_ms IS NOT NULL AND NEW.end_ms>max_ms THEN
        RAISE EXCEPTION 'Segment exceeds the linked recording duration' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END
$check$;
CREATE TRIGGER qh_segment_range BEFORE INSERT OR UPDATE ON quality_hub.quality_transcriptsegment
    FOR EACH ROW EXECUTE FUNCTION quality_hub.qh_core_check_segment();

CREATE FUNCTION quality_hub.qh_core_fixed_source() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $check$
BEGIN
    RAISE EXCEPTION 'Source content is versioned. Add a new revision instead.' USING ERRCODE='23514';
END
$check$;
CREATE TRIGGER qh_recording_revision BEFORE UPDATE OF interaction_id,object_key,provider,source_version,duration_ms
    ON quality_hub.quality_recording FOR EACH ROW
    WHEN ((OLD.interaction_id,OLD.object_key,OLD.provider,OLD.source_version,OLD.duration_ms)
      IS DISTINCT FROM (NEW.interaction_id,NEW.object_key,NEW.provider,NEW.source_version,NEW.duration_ms))
    EXECUTE FUNCTION quality_hub.qh_core_fixed_source();
CREATE TRIGGER qh_transcript_revision BEFORE UPDATE ON quality_hub.quality_transcript FOR EACH ROW
    WHEN (OLD.* IS DISTINCT FROM NEW.*) EXECUTE FUNCTION quality_hub.qh_core_fixed_source();
CREATE TRIGGER qh_segment_revision BEFORE UPDATE ON quality_hub.quality_transcriptsegment FOR EACH ROW
    WHEN (OLD.* IS DISTINCT FROM NEW.*) EXECUTE FUNCTION quality_hub.qh_core_fixed_source();


-- Optional projections of completed analyses. No review writes, media payloads or workers.
CREATE TABLE quality_hub.quality_criterion (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    rubric_version varchar(80) NOT NULL REFERENCES quality_hub.quality_reviewrubric(version),
    code varchar(80) NOT NULL CHECK (code ~ '^[A-Za-z0-9_-]+$'),
    title varchar(300) NOT NULL CHECK (btrim(title) <> ''),
    max_score numeric(8,2) NOT NULL CHECK (max_score > 0 AND max_score <> 'NaN'::numeric),
    UNIQUE (rubric_version,code),
    UNIQUE (id,rubric_version,max_score)
);

-- Either one exact source key or a native analysis. IQA and teaching occupy
-- separate fingerprint namespaces even if they describe the same interaction.
CREATE TABLE quality_hub.quality_analysis (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    interaction_id uuid NOT NULL,
    transcript_id uuid NOT NULL,
    rubric_version varchar(80) NOT NULL REFERENCES quality_hub.quality_reviewrubric(version),
    source_session_id uuid,
    occurrence_id varchar(160),
    origin text GENERATED ALWAYS AS (
        CASE WHEN source_session_id IS NOT NULL THEN 'iqa'
             WHEN occurrence_id IS NOT NULL THEN 'teaching' ELSE 'native' END
    ) STORED,
    fingerprint varchar(64) NOT NULL CHECK (btrim(fingerprint) <> ''),
    model varchar(100) NOT NULL CHECK (btrim(model) <> ''),
    prompt_version varchar(40) NOT NULL CHECK (btrim(prompt_version) <> ''),
    recorded_at timestamptz NOT NULL DEFAULT now(),
    CHECK (num_nonnulls(source_session_id,occurrence_id) <= 1),
    FOREIGN KEY (transcript_id,interaction_id)
        REFERENCES quality_hub.quality_transcript(id,interaction_id),
    FOREIGN KEY (interaction_id,source_session_id)
        REFERENCES quality_hub.quality_session(id,source_session_id),
    FOREIGN KEY (interaction_id,occurrence_id)
        REFERENCES quality_hub.quality_session(id,occurrence_id),
    FOREIGN KEY (source_session_id,fingerprint)
        REFERENCES quality_hub.quality_iqamomentanalysis(session_id,fingerprint),
    FOREIGN KEY (occurrence_id,fingerprint)
        REFERENCES quality_hub.quality_teachinganalysis(occurrence_id,fingerprint),
    UNIQUE (interaction_id,origin,fingerprint),
    UNIQUE (id,rubric_version),
    UNIQUE (id,transcript_id)
);
CREATE INDEX qh_ev_analysis_rubric ON quality_hub.quality_analysis(rubric_version);
CREATE INDEX qh_ev_analysis_transcript ON quality_hub.quality_analysis(transcript_id,interaction_id);
CREATE INDEX qh_ev_analysis_session ON quality_hub.quality_analysis(interaction_id,source_session_id);
CREATE INDEX qh_ev_analysis_occurrence ON quality_hub.quality_analysis(interaction_id,occurrence_id);
CREATE INDEX qh_ev_analysis_iqa ON quality_hub.quality_analysis(source_session_id,fingerprint);
CREATE INDEX qh_ev_analysis_teaching ON quality_hub.quality_analysis(occurrence_id,fingerprint);

-- Validate the source snapshot at ingestion. Acquire a share lock until commit.
CREATE FUNCTION quality_hub.qh_ev_check_source() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $check$
BEGIN
    IF TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION 'Analysis snapshots are immutable' USING ERRCODE='23514';
    END IF;
    IF NEW.source_session_id IS NOT NULL THEN
        PERFORM 1 FROM quality_hub.quality_iqamomentanalysis
          WHERE session_id=NEW.source_session_id AND fingerprint=NEW.fingerprint
            AND status='completed' AND model=NEW.model AND prompt_version=NEW.prompt_version
          FOR SHARE;
    ELSIF NEW.occurrence_id IS NOT NULL THEN
        PERFORM 1 FROM quality_hub.quality_teachinganalysis
          WHERE occurrence_id=NEW.occurrence_id AND fingerprint=NEW.fingerprint
            AND status='completed' AND model=NEW.model AND prompt_version=NEW.prompt_version
          FOR SHARE;
    ELSE
        RETURN NEW;
    END IF;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Missing or incompatible completed analysis' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END
$check$;
CREATE TRIGGER qh_ev_source BEFORE INSERT OR UPDATE ON quality_hub.quality_analysis
    FOR EACH ROW EXECUTE FUNCTION quality_hub.qh_ev_check_source();

CREATE TABLE quality_hub.quality_criterionresult (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    analysis_id uuid NOT NULL,
    rubric_version varchar(80) NOT NULL,
    criterion_id uuid NOT NULL,
    max_score numeric(8,2) NOT NULL,
    score numeric(8,2),
    evidence_state text NOT NULL CHECK (evidence_state IN ('observed','absent','insufficient','not_applicable')),
    CHECK (score BETWEEN 0 AND max_score),
    CHECK ((evidence_state IN ('observed','absent')) = (score IS NOT NULL)),
    FOREIGN KEY (analysis_id,rubric_version)
        REFERENCES quality_hub.quality_analysis(id,rubric_version),
    FOREIGN KEY (criterion_id,rubric_version,max_score)
        REFERENCES quality_hub.quality_criterion(id,rubric_version,max_score),
    UNIQUE (analysis_id,rubric_version,criterion_id),
    UNIQUE (id,analysis_id,evidence_state)
);
CREATE INDEX qh_ev_result_criterion ON quality_hub.quality_criterionresult(criterion_id,rubric_version,max_score);

-- One exact segment per quote. Read the body through the segment reference.
CREATE TABLE quality_hub.quality_evidencequote (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    analysis_id uuid NOT NULL,
    transcript_id uuid NOT NULL,
    result_id uuid,
    result_state text GENERATED ALWAYS AS
        (CASE WHEN result_id IS NOT NULL THEN 'observed'::text END) STORED,
    segment_id uuid NOT NULL,
    start_ms bigint NOT NULL,
    end_ms bigint NOT NULL,
    FOREIGN KEY (analysis_id,transcript_id)
        REFERENCES quality_hub.quality_analysis(id,transcript_id),
    FOREIGN KEY (result_id,analysis_id,result_state)
        REFERENCES quality_hub.quality_criterionresult(id,analysis_id,evidence_state),
    FOREIGN KEY (segment_id,transcript_id,start_ms,end_ms)
        REFERENCES quality_hub.quality_transcriptsegment(id,transcript_id,start_ms,end_ms),
    UNIQUE NULLS NOT DISTINCT (analysis_id,transcript_id,segment_id,result_id),
    UNIQUE (id,analysis_id,transcript_id,start_ms,end_ms)
);
CREATE INDEX qh_ev_quote_result ON quality_hub.quality_evidencequote(result_id,analysis_id,result_state);
CREATE INDEX qh_ev_quote_segment ON quality_hub.quality_evidencequote(segment_id,transcript_id,start_ms,end_ms);

CREATE TABLE quality_hub.quality_videoclip (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    recording_id uuid NOT NULL,
    interaction_id uuid NOT NULL,
    duration_ms bigint NOT NULL,
    start_ms bigint NOT NULL,
    end_ms bigint NOT NULL,
    profile_key varchar(80) NOT NULL CHECK (profile_key ~ '^[A-Za-z0-9_-]+$'),
    automatic boolean NOT NULL DEFAULT true,
    sentence_complete boolean NOT NULL,
    state text NOT NULL DEFAULT 'planned' CHECK (state IN ('planned','ready','blocked','failed','retired')),
    library_key varchar(128) CHECK (library_key ~ '^[A-Za-z0-9_-]+$'),
    video_key varchar(128) CHECK (video_key ~ '^[A-Za-z0-9_-]+$'),
    CHECK (0 <= start_ms AND start_ms < end_ms AND end_ms <= duration_ms),
    CHECK (NOT automatic OR (sentence_complete AND end_ms - start_ms <= 45000)),
    CHECK ((library_key IS NULL) = (video_key IS NULL)),
    CHECK (state <> 'ready' OR video_key IS NOT NULL),
    FOREIGN KEY (recording_id,interaction_id,duration_ms)
        REFERENCES quality_hub.quality_recording(id,interaction_id,duration_ms),
    UNIQUE (recording_id,interaction_id,duration_ms,start_ms,end_ms,profile_key),
    UNIQUE (library_key,video_key),
    UNIQUE (id,recording_id,interaction_id,start_ms,end_ms)
);

-- Readiness is an ingestion check. Never block revocation of an upstream object.
CREATE FUNCTION quality_hub.qh_ev_check_access() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $check$
BEGIN
    PERFORM 1 FROM quality_hub.quality_recording
      WHERE id=NEW.recording_id AND access_state='verified'
      FOR SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Ready clip requires verified recording access' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END
$check$;
CREATE TRIGGER qh_ev_ready BEFORE INSERT OR UPDATE ON quality_hub.quality_videoclip
    FOR EACH ROW WHEN (NEW.state='ready') EXECUTE FUNCTION quality_hub.qh_ev_check_access();

-- A moment can remain text only. MATCH FULL prevents partially populated clips.
CREATE TABLE quality_hub.quality_moment (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    analysis_id uuid NOT NULL,
    moment_key varchar(64) NOT NULL CHECK (btrim(moment_key) <> ''),
    polarity text NOT NULL CHECK (polarity IN ('positive','negative')),
    transcript_id uuid NOT NULL,
    quote_id uuid NOT NULL,
    quote_start_ms bigint NOT NULL,
    quote_end_ms bigint NOT NULL,
    clip_id uuid,
    recording_id uuid,
    interaction_id uuid,
    clip_start_ms bigint,
    clip_end_ms bigint,
    CHECK (clip_id IS NULL OR (clip_start_ms <= quote_start_ms AND quote_end_ms <= clip_end_ms)),
    FOREIGN KEY (quote_id,analysis_id,transcript_id,quote_start_ms,quote_end_ms)
        REFERENCES quality_hub.quality_evidencequote(id,analysis_id,transcript_id,start_ms,end_ms),
    FOREIGN KEY (transcript_id,recording_id,interaction_id)
        REFERENCES quality_hub.quality_transcript(id,recording_id,interaction_id),
    FOREIGN KEY (clip_id,recording_id,interaction_id,clip_start_ms,clip_end_ms)
        REFERENCES quality_hub.quality_videoclip(id,recording_id,interaction_id,start_ms,end_ms) MATCH FULL,
    UNIQUE (analysis_id,moment_key)
);
CREATE INDEX qh_ev_moment_quote ON quality_hub.quality_moment(quote_id,analysis_id,transcript_id,quote_start_ms,quote_end_ms);
CREATE INDEX qh_ev_moment_transcript ON quality_hub.quality_moment(transcript_id,recording_id,interaction_id);
CREATE INDEX qh_ev_moment_clip ON quality_hub.quality_moment(clip_id,recording_id,interaction_id,clip_start_ms,clip_end_ms);


-- This stage owns only a delivery ledger for the single Quality Hub library.
-- Reference IDs are internal IDs, not URLs, API keys or video payloads.
CREATE TABLE quality_hub.quality_streamvideo (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    source_kind text NOT NULL CHECK (source_kind IN ('clip','recording','general')),
    source_id uuid NOT NULL,
    clip_id uuid GENERATED ALWAYS AS
        (CASE WHEN source_kind='clip' THEN source_id END) STORED
        REFERENCES quality_hub.quality_videoclip(id) ON DELETE RESTRICT,
    recording_id uuid GENERATED ALWAYS AS
        (CASE WHEN source_kind='recording' THEN source_id END) STORED
        REFERENCES quality_hub.quality_recording(id) ON DELETE RESTRICT,
    media_sha256 text NOT NULL UNIQUE CHECK (media_sha256 ~ '^[0-9a-f]{64}$'),
    category text NOT NULL,
    library_id bigint NOT NULL CHECK (library_id=857938),
    collection_id uuid NOT NULL,
    video_id uuid,
    requested_by_id uuid NOT NULL REFERENCES quality_hub.quality_user(id) ON DELETE RESTRICT,
    state text NOT NULL DEFAULT 'creating'
        CHECK (state IN ('creating','reserved','processing','ready','failed','review')),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (source_kind,source_id),
    UNIQUE (library_id,video_id),
    CHECK ((source_kind='clip' AND category IN ('positive','negative'))
        OR (source_kind='recording' AND category IN ('live','coaching'))
        OR (source_kind='general' AND category='general')),
    CHECK (state='review' OR ((state='creating')=(video_id IS NULL)))
);
CREATE INDEX qh_stream_clip ON quality_hub.quality_streamvideo(clip_id);
CREATE INDEX qh_stream_recording ON quality_hub.quality_streamvideo(recording_id);
CREATE INDEX qh_stream_requested ON quality_hub.quality_streamvideo(requested_by_id,created_at DESC);

-- Resolve the particular asset, never inherit the polarity of a child clip
-- for a complete recording or infer a category from filenames.
CREATE FUNCTION quality_hub.qh_stream_category(k text, src uuid) RETURNS text
LANGUAGE sql STABLE STRICT SET search_path=pg_catalog AS $route$
    SELECT CASE k
      WHEN 'general' THEN CASE WHEN NOT EXISTS (
          SELECT 1 FROM quality_hub.quality_recording WHERE id=src
          UNION ALL SELECT 1 FROM quality_hub.quality_videoclip WHERE id=src
        ) THEN 'general' END
      WHEN 'clip' THEN (
        SELECT CASE WHEN count(DISTINCT m.polarity)=1 THEN min(m.polarity) END
        FROM quality_hub.quality_videoclip c
        JOIN quality_hub.quality_recording r ON r.id=c.recording_id
        JOIN quality_hub.quality_moment m ON m.clip_id=c.id
        WHERE c.id=src AND r.access_state='verified' AND c.state IN ('planned','ready')
      )
      WHEN 'recording' THEN (
        SELECT CASE lower(btrim(s.session_type))
          WHEN 'live_session' THEN 'live'
          WHEN 'live-session' THEN 'live'
          WHEN 'live' THEN 'live'
          WHEN 'monthly_coaching' THEN 'coaching'
          WHEN 'coaching_session' THEN 'coaching'
          WHEN 'coaching' THEN 'coaching'
          WHEN 'mcm' THEN 'coaching'
          WHEN 'form_monthly_coaching' THEN 'coaching'
          WHEN 'progress_review' THEN 'coaching'
          WHEN 'progress-review' THEN 'coaching'
          WHEN 'pr' THEN 'coaching'
          WHEN 'form_progress_review' THEN 'coaching'
        END
        FROM quality_hub.quality_recording r
        JOIN quality_hub.quality_session s ON s.id=r.interaction_id
        WHERE r.id=src AND r.access_state='verified'
      )
    END
$route$;

CREATE FUNCTION quality_hub.qh_stream_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $guard$
BEGIN
    IF TG_OP='INSERT' THEN
        IF NEW.state <> 'creating' OR NEW.video_id IS NOT NULL THEN
            RAISE EXCEPTION 'Create a reservation first' USING ERRCODE='23514';
        END IF;
        IF NEW.source_kind='clip' AND EXISTS (
            SELECT 1 FROM quality_hub.quality_videoclip WHERE id=NEW.source_id AND video_key IS NOT NULL
        ) THEN
            RAISE EXCEPTION 'Clip already has a provider reference' USING ERRCODE='23514';
        END IF;
    ELSIF TG_OP='UPDATE' THEN
        IF (OLD.id,OLD.source_kind,OLD.source_id,OLD.requested_by_id,OLD.media_sha256,OLD.category,
            OLD.library_id,OLD.collection_id,OLD.created_at)
          IS DISTINCT FROM (NEW.id,NEW.source_kind,NEW.source_id,NEW.requested_by_id,NEW.media_sha256,
            NEW.category,NEW.library_id,NEW.collection_id,NEW.created_at)
          OR (OLD.video_id IS NOT NULL AND OLD.video_id IS DISTINCT FROM NEW.video_id)
          OR (OLD.video_id IS NULL AND NEW.video_id IS NOT NULL AND NEW.state <> 'reserved')
          OR NOT ((OLD.state='creating' AND NEW.state IN ('reserved','review'))
              OR (OLD.state='reserved' AND NEW.state IN ('processing','review'))
              OR (OLD.state='processing' AND NEW.state IN ('ready','failed','review'))) THEN
            RAISE EXCEPTION 'Invalid stream transition' USING ERRCODE='23514';
        END IF;
        NEW.updated_at=clock_timestamp();
    END IF;
    IF NEW.state IN ('creating','ready') AND
       quality_hub.qh_stream_category(NEW.source_kind,NEW.source_id) IS DISTINCT FROM NEW.category THEN
        RAISE EXCEPTION 'Ineligible or inconsistent stream source' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END
$guard$;
CREATE TRIGGER qh_stream_transition BEFORE INSERT OR UPDATE ON quality_hub.quality_streamvideo
    FOR EACH ROW EXECUTE FUNCTION quality_hub.qh_stream_guard();


COMMENT ON TABLE quality_hub.quality_person IS 'quality_stream.0001_quality_hub_video';
COMMENT ON TABLE quality_hub.quality_programme IS 'quality_stream.0001_quality_hub_video';
COMMENT ON TABLE quality_hub.quality_interaction IS 'quality_stream.0001_quality_hub_video';
COMMENT ON TABLE quality_hub.quality_session IS 'quality_stream.0001_quality_hub_video';
COMMENT ON TABLE quality_hub.quality_recording IS 'quality_stream.0001_quality_hub_video';
COMMENT ON TABLE quality_hub.quality_transcript IS 'quality_stream.0001_quality_hub_video';
COMMENT ON TABLE quality_hub.quality_transcriptsegment IS 'quality_stream.0001_quality_hub_video';
COMMENT ON TABLE quality_hub.quality_criterion IS 'quality_stream.0001_quality_hub_video';
COMMENT ON TABLE quality_hub.quality_analysis IS 'quality_stream.0001_quality_hub_video';
COMMENT ON TABLE quality_hub.quality_criterionresult IS 'quality_stream.0001_quality_hub_video';
COMMENT ON TABLE quality_hub.quality_evidencequote IS 'quality_stream.0001_quality_hub_video';
COMMENT ON TABLE quality_hub.quality_videoclip IS 'quality_stream.0001_quality_hub_video';
COMMENT ON TABLE quality_hub.quality_moment IS 'quality_stream.0001_quality_hub_video';
COMMENT ON TABLE quality_hub.quality_streamvideo IS 'quality_stream.0001_quality_hub_video';
"""

REVERSE = r"""
DROP TABLE quality_hub.quality_streamvideo RESTRICT;
DROP TABLE quality_hub.quality_moment RESTRICT;
DROP TABLE quality_hub.quality_videoclip RESTRICT;
DROP TABLE quality_hub.quality_evidencequote RESTRICT;
DROP TABLE quality_hub.quality_criterionresult RESTRICT;
DROP TABLE quality_hub.quality_analysis RESTRICT;
DROP TABLE quality_hub.quality_criterion RESTRICT;
DROP TABLE quality_hub.quality_transcriptsegment RESTRICT;
DROP TABLE quality_hub.quality_transcript RESTRICT;
DROP TABLE quality_hub.quality_recording RESTRICT;
DROP TABLE quality_hub.quality_session RESTRICT;
DROP TABLE quality_hub.quality_interaction RESTRICT;
DROP TABLE quality_hub.quality_programme RESTRICT;
DROP TABLE quality_hub.quality_person RESTRICT;
DROP FUNCTION quality_hub.qh_stream_guard() RESTRICT;
DROP FUNCTION quality_hub.qh_stream_category(text,uuid) RESTRICT;
DROP FUNCTION quality_hub.qh_ev_check_access() RESTRICT;
DROP FUNCTION quality_hub.qh_ev_check_source() RESTRICT;
DROP FUNCTION quality_hub.qh_core_fixed_source() RESTRICT;
DROP FUNCTION quality_hub.qh_core_check_segment() RESTRICT;
"""

class Migration(migrations.Migration):
    atomic = True
    dependencies = []
    operations = [migrations.RunSQL(sql=[FORWARD], reverse_sql=[REVERSE])]
