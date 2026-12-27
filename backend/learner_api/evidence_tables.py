"""Verify or create evidence tables on the Neon (`enrolment`) DB.

Existing complete schemas use read-only checks. New schemas use idempotent DDL.
The Neon schemas are authored/owned outside Django, so we manage these with raw
SQL rather than Django migrations — consistent with the rest of learner_api.

  curriculum.evidence_files
      Full upload lifecycle record (quarantine -> approved/rejected). Adapted to
      this project: learners are addressed by (learner_kind, learner_id), NOT the
      Django auth_user the generic spec assumes.
          Training_plan_details  json snapshot of the training-plan context the
          file was uploaded against (module/week/component identity+titles), so
          an evidence row is still traceable back to its assignment even if the
          curriculum is later restructured.

  "Learner"."Evidence"
      The learner-facing index requested for approved evidence: a row is inserted
      the moment a blob lands in AZURE_APPROVED_CONTAINER.
          id            identity PK
          Azure_id      the blob name / identifier in Azure
          Evidence_name the original filename
          Evidence_path the approved-container blob URL
"""
from django.db import connections

_READY = False

_REQUIRED_COLUMNS = {
    'evidence_files': {
        'id', 'learner_kind', 'learner_id', 'azure_oid', 'section_ref',
        'container', 'blob_name', 'original_filename', 'content_type',
        'size_bytes', 'status', 'scan_result', 'uploaded_by', 'uploaded_at',
        'reviewed_at', 'Training_plan_details', 'component_ref',
        'progress_entry_id',
    },
    'Evidence': {'id', 'Azure_id', 'Evidence_name', 'Evidence_path'},
}
_REQUIRED_INDEXES = {
    'idx_evidence_files_learner', 'idx_evidence_files_section',
    'idx_evidence_files_status', 'idx_evidence_files_component_ref',
    'idx_evidence_files_progress_entry',
}


def _schema_ready(cur):
    """Existing deployments need no DDL just to accept an evidence upload.

    The app's write role can insert evidence but may not own these tables, so
    even an idempotent ALTER TABLE would make the first upload fail with 500.
    """
    cur.execute(
        'select to_regclass(%s) is not null, to_regclass(%s) is not null',
        ['"Learner"."evidence_files"', '"Learner"."Evidence"'],
    )
    if cur.fetchone() != (True, True):
        return False
    cur.execute(
        'select table_name, column_name from information_schema.columns '
        'where table_schema = %s and table_name in (%s, %s)',
        ['Learner', 'evidence_files', 'Evidence'],
    )
    found = {table: set() for table in _REQUIRED_COLUMNS}
    for table, column in cur.fetchall():
        if table in found:
            found[table].add(column)
    if any(not required <= found[table] for table, required in _REQUIRED_COLUMNS.items()):
        return False
    cur.execute(
        'select indexname from pg_indexes where schemaname = %s and tablename = %s',
        ['Learner', 'evidence_files'],
    )
    return _REQUIRED_INDEXES <= {row[0] for row in cur.fetchall()}


def ensure_evidence_tables():
    global _READY
    if _READY:
        return
    with connections["enrolment"].cursor() as cur:
        if _schema_ready(cur):
            _READY = True
            return
        # Lifecycle table (own metadata + status). Kept in the curriculum schema
        # alongside the other app-owned Neon tables.
        cur.execute("create schema if not exists \"Learner\"")
        cur.execute(
            """
            create table if not exists "Learner"."evidence_files" (
                id                uuid primary key,
                learner_kind      varchar(32)  not null,
                learner_id        varchar(128) not null,
                azure_oid         varchar(128),
                section_ref       varchar(255) not null,
                container         varchar(128) not null,
                blob_name         varchar(1024) not null unique,
                original_filename varchar(512) not null,
                content_type      varchar(255) not null,
                size_bytes        bigint not null,
                status            varchar(16) not null default 'pending',
                scan_result       varchar(32),
                uploaded_by       varchar(255),
                uploaded_at       timestamptz not null default now(),
                reviewed_at       timestamptz,
                "Training_plan_details" json
            )
            """
        )
        cur.execute('alter table "Learner"."evidence_files" add column if not exists "Training_plan_details" json')
        cur.execute('alter table "Learner"."evidence_files" add column if not exists component_ref text')
        cur.execute('alter table "Learner"."evidence_files" add column if not exists progress_entry_id bigint')
        cur.execute("create index if not exists idx_evidence_files_learner on \"Learner\".evidence_files (learner_kind, learner_id)")
        cur.execute("create index if not exists idx_evidence_files_section on \"Learner\".evidence_files (section_ref)")
        cur.execute("create index if not exists idx_evidence_files_status  on \"Learner\".evidence_files (status)")
        cur.execute(
            'create index if not exists idx_evidence_files_component_ref '
            'on "Learner"."evidence_files" (component_ref) where component_ref is not null'
        )
        cur.execute(
            'create index if not exists idx_evidence_files_progress_entry '
            'on "Learner"."evidence_files" (progress_entry_id) where progress_entry_id is not null'
        )

        # The requested approved-evidence index in the "Learner" schema.
        cur.execute('create schema if not exists "Learner"')
        cur.execute(
            '''
            create table if not exists "Learner"."Evidence" (
                "id" integer primary key generated always as identity,
                "Azure_id" text,
                "Evidence_name" text,
                "Evidence_path" text
            )
            '''
        )
    _READY = True
