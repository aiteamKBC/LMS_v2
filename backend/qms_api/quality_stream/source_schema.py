"""Isolated, additive migration for external references. No change to the 14 video tables."""
from hashlib import sha256
from .intake import check,verify_database
from . import schema

APP='quality_stream_links'
NAME='0001_external_video_map'
REL='quality_hub.quality_video_source_map'
EXPECTED='9ab5d3a1545877fbee01f42aa90923e9b75bfe00e7a158e00b5679cd06d2eb9f'
DDL="""
CREATE TABLE quality_hub.quality_video_source_map (
    source_id uuid PRIMARY KEY,
    source_kind text NOT NULL CHECK(source_kind IN ('recording','general')),
    recording_id uuid GENERATED ALWAYS AS
       (CASE WHEN source_kind='recording' THEN source_id END) STORED
       REFERENCES quality_hub.quality_recording(id) ON DELETE RESTRICT,
    category text NOT NULL,
    library_id bigint NOT NULL CHECK(library_id>0 AND library_id<>857938),
    library_name varchar(36) NOT NULL CHECK(library_name ~ '^[A-Za-z][A-Za-z0-9_-]{0,35}$'),
    video_id uuid NOT NULL,
    collection_id uuid,
    collection_name varchar(512) CHECK(collection_name IS NULL OR collection_id IS NOT NULL),
    video_title varchar(1024),
    media_sha256 text NOT NULL UNIQUE CHECK(media_sha256 ~ '^[0-9a-f]{64}$'),
    source_revision varchar(64) NOT NULL,
    duration_ms bigint NOT NULL CHECK(duration_ms>0),
    requested_by_id uuid NOT NULL REFERENCES quality_hub.quality_user(id) ON DELETE RESTRICT,
    login_id bigint NOT NULL CHECK(login_id>0),
    state text NOT NULL DEFAULT 'verified' CHECK(state IN ('verified','unavailable','revoked')),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    checked_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK((source_kind='recording' AND category IN ('live','coaching')) OR
          (source_kind='general' AND category='general')),
    UNIQUE(library_id,video_id)
);
CREATE INDEX qh_map_login_time ON quality_hub.quality_video_source_map(login_id,created_at DESC);
CREATE INDEX qh_map_recording ON quality_hub.quality_video_source_map(recording_id);
CREATE INDEX qh_map_actor ON quality_hub.quality_video_source_map(requested_by_id);
COMMENT ON TABLE quality_hub.quality_video_source_map IS 'quality_stream_links.0001_external_video_map';
"""


def present(db):
    return db.execute("SELECT to_regclass(%s) IS NOT NULL",(REL,)).fetchone()[0]


def signature(db):
    rows=db.execute("""
      WITH rel AS (SELECT 'quality_hub.quality_video_source_map'::regclass AS id)
      SELECT 'col',a.attname::text,format_type(a.atttypid,a.atttypmod),a.attnotnull::text,
             a.attgenerated::text, coalesce(pg_get_expr(d.adbin,d.adrelid),'')
        FROM pg_attribute a JOIN rel r ON a.attrelid=r.id
        LEFT JOIN pg_attrdef d ON d.adrelid=a.attrelid AND d.adnum=a.attnum
        WHERE a.attnum>0 AND NOT a.attisdropped
      UNION ALL SELECT 'key',conname::text,pg_get_constraintdef(oid),convalidated::text,conenforced::text,''
        FROM pg_constraint JOIN rel ON conrelid=rel.id
      UNION ALL SELECT 'idx',pg_get_indexdef(indexrelid),indisvalid::text,indisready::text,indislive::text,''
        FROM pg_index JOIN rel ON indrelid=rel.id
      UNION ALL SELECT 'trg',tgname::text,pg_get_triggerdef(oid),tgenabled::text,'',''
        FROM pg_trigger JOIN rel ON tgrelid=rel.id WHERE NOT tgisinternal
      """).fetchall()
    return sha256(repr(sorted(rows)).encode()).hexdigest()


def inspect(db):
    rows=db.execute('SELECT name FROM quality_hub.django_migrations WHERE app=%s',(APP,)).fetchall()
    if not rows and not present(db):
        return 'pending'
    check(rows==[(NAME,)] and present(db) and signature(db)==EXPECTED,'mapping_definition_conflict')
    return 'installed'


def run(db,action,expected=None,confirm=None):
    actual=verify_database(db)
    check(action in ('plan','rehearse','apply'),'invalid_map_action')
    with db.transaction(force_rollback=action=='rehearse'):
        if action=='plan':
            db.execute('SET TRANSACTION READ ONLY')
        db.execute('SET LOCAL search_path=pg_catalog')
        db.execute("SET LOCAL lock_timeout='2s'")
        db.execute("SET LOCAL statement_timeout='15s'")
        check(schema.target(db)==actual,'target_changed')
        if action!='plan':
            check(expected==actual,'exact_target_required')
            if action=='apply':
                check(confirm==f'ADD-MAP@{actual}','explicit_map_confirmation_required')
            check(db.execute('SELECT pg_try_advisory_xact_lock(857938, 2001)').fetchone()[0],'busy')
        state=inspect(db)
        if action=='plan':
            return f'{actual} | {state} | one external mapping table | read only'
        if state=='installed':
            return f'{actual} | installed | no change'
        db.execute(DDL)
        check(signature(db)==EXPECTED,'unexpected_mapping_definition')
        if action=='rehearse':
            return f'{actual} | rehearsal rolled back'
        db.execute('INSERT INTO quality_hub.django_migrations(app,name,applied) VALUES(%s,%s,now())',
                   (APP,NAME))
        check(inspect(db)=='installed' and schema.inspect(db)=='installed','migration_validation_failed')
        return f'{actual} | map installed'
