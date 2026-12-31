# Studio Production schema proposal — not applied

Audit date: 28 December 2026. Branch: `production-studio`.
Production was inspected using read-only metadata queries and EXPLAIN without
ANALYZE. No migration, DDL, indexing job or learner-data update was executed.

## Minimum additions

| Feature | Required additions | Existing authoritative owner |
| --- | --- | --- |
| Reading Notebook | One table: `Learner.reading_workspaces` | `learner_api/migrations/0030_studio_reading_workspaces.py`; [existing proposal](reading_workspaces.proposal.sql) |
| RAG | One `studio_knowledge` schema, nine derived tables, two functions, one trigger and nine supporting indexes, plus their declared constraints/generated search columns | `studio_knowledge_index/migrations/0001_initial.py` and its `.sql` file |
| RAG canonical prerequisite | One non-partial, immediate unique index on `curriculum.weeks(id, module_catalogue_id)` | Requires a separately reviewed canonical-schema migration before the derived RAG migration |
| Community | **None** | Removed from Studio navigation, routes, providers and installed apps; its seven tables are excluded |

The Notebook table stores account ID, component reference, document version,
JSON preferences/notes, optimistic revision, and created/updated timestamps.
Its primary key is `(account_id, component_ref, document_version)` and its
account foreign key targets the existing `login.Login_accounts(id)` primary key.
It does not replace progress, activity timers, grades or learning records.

The nine RAG tables are `documents`, `document_versions`, `extractions`,
`source_associations`, `chunk_texts`, `chunk_occurrences`, `embedding_profiles`,
`embeddings` and `index_jobs`. The existing SQL defines their exact types,
checks, foreign keys and lifecycle constraints. `source_revision` reads the
canonical curriculum and `web_week_points`; `immutable_profile` protects the
embedding profile identity. No Free Course relationship is proposed.

Production already has PostgreSQL 18.7, pgvector 0.8.6, the required hash/UUID
functions and canonical columns. It does **not** have the Notebook table or
RAG schema. The existing single-column weeks primary key is insufficient for
RAG's composite foreign key, even though `id` alone is unique. The preflight
now detects this missing prerequisite before executing any DDL.

The additional canonical index would have the following definition (proposal
only; not an instruction to execute):

```sql
CREATE UNIQUE INDEX studio_knowledge_week_module_key
    ON curriculum.weeks (id, module_catalogue_id);
```

This redundant uniqueness key supports the existing composite relationship;
it does not change week identities, modules, historical records or learner
values. Deployment planning must choose the approved index-build mechanism and
lock budget. The derived-only migration deliberately does not repair canonical
storage itself. Its preflight remains blocked until this prerequisite exists.

## Approved RAG scope

Only the existing **Risk Management** and **Stakeholder Management** module
families are in this release. Read-only Production inspection found 17 matching
canonical module records: seven pass the existing module visibility predicate,
ten are currently excluded by that predicate. Every inspected component maps
to a week in its own canonical module; no mismatched week/module relationships
were found. Visibility alone does not grant learner access or authorize indexing.
Existing assignment, source approval, content visibility and access checks remain
required.

The seven visible canonical mappings are:

| Family | Production module ID |
| --- | --- |
| Risk Management legacy variant | `MOD-202608227739EC14E0CC` |
| Risk Management | `MOD-20260912133526796221` |
| Risk Management | `MOD-20260916132543446957B40D238B7516` |
| Risk Management | `MOD-20261001110237531696ACBE5C3BB08E` |
| Stakeholder Management | `MOD-202610042359447369635E44A6808359` |
| Stakeholder Management | `MOD-202612032207125533093DC31D46D67A` |
| Stakeholder Management | `MOD-KBC-PMP-M01-SMR` |

These are mapping evidence, not a new allowlist or authorization to index every
variant. Free Courses and all other modules are excluded from this release's RAG
scope. Current hybrid retrieval is not switched to another mode or supplied
fabricated results. Runtime compatibility remains **FAIL** for missing storage;
installation and live retrieval validation remain **BLOCKED** pending separate
approval and a verified rehearsal. No approval to execute is inferred here.

Detailed evidence is local in
`docs/frontend-features/studio-schema-audit/continuation/`: the schema requirement
snapshot, canonical unique-index snapshot and full query/dependency inventories.
