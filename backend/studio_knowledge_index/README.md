# Studio knowledge index migration ownership

This Django app owns only the derived PostgreSQL schema and its migration
history. It has no models, HTTP endpoints, workers, extraction, retrieval,
authorization or business services. Those remain in
`learner_api.studio_ai.knowledge` and the existing `knowledge_base` worker.

The unapplied `0001_initial` retains the nine derived tables. Its canonical
preflight and source revision function use Production's `deleted_at` and
`deleted_via_parent` columns, not Dev's removed `status` assumptions. Revision
hashes include all three curriculum levels' deletion markers so an archive or
restore invalidates indexed content. Catalog and retrieval visibility reuse
Production's learner-facing module/week/component rules. No migration was
executed as part of the Studio Home 503 fix.

It depends on the
current main learner 0029 baseline and the actual curriculum 0082
Point-table owner, not learner 0044–0047 or Coach migrations. Its preflight reads
existing prerequisites and fails rather than repairing canonical storage or
adopting a schema installed by the retired unpublished learner 0048 draft.
It also checks the exact valid, non-partial unique keys required by its
canonical foreign keys. Production's existing weeks primary key does not
satisfy the `(id, module_catalogue_id)` foreign key; the separately reviewed
[Production schema proposal](../sql/studio_production_schema_requirements.md)
records this prerequisite. No canonical index is created by the preflight.

After target verification and separate owner approval, from `backend`:

```powershell
python manage.py migrate_studio_knowledge --execute-development --plan
python manage.py migrate_studio_knowledge --execute-development
```

Require a plan containing this one migration only. Runtime reads still use the
`enrolment` alias; migration DDL uses `default`. Do not migrate another alias,
fake history or install the SQL independently. Legacy retrieval remains default.

The guarded MigrationExecutor resolves dependencies and records history normally,
without emitting post_migrate for unrelated apps. It never disconnects signals
or inserts history manually. This app has no models, permission declarations,
signal receivers or startup hooks and therefore needs no post_migrate effects.
The operator transaction checks exact schema fingerprints and unchanged unrelated
content types, permissions, Coach functions and canonical columns/triggers before
commit. Busy canonical parents fail immediately; the lock timeout is 3 seconds.

Isolated reverse is exercised by the disposable rehearsal. Shared reversal is not
enabled by this forward-only Development command and needs separate approval;
do not fall back to general migrate, which can provision unrelated permissions.
Full target checks, approved pilot scope and bounded
indexing/verification commands are in the local
[execution package](../../docs/frontend-features/studio-ai/hybrid-rag/migration-pilot-execution.md).

Rehearse via `python backend/scripts/test_studio_knowledge_postgres.py
--migration-rehearsal` from the repository root. This uses only a verified,
labelled disposable PostgreSQL/pgvector container and denies external network
and provider connections. Generic application test modes that disable the
canonical migration graph also disable this migration-only app; this dedicated
runner tests its actual graph and DDL.
