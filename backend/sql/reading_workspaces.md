Main branch port: fresh installations are now owned by `learner_api.0030_studio_reading_workspaces`. Review its migration plan and target before applying. The SQL proposal below remains reference material and must not be run separately. Existing tables require schema/history reconciliation.

# Reading workspace schema contract and provisioning proposal

Verified 2026-12-08 using catalogue-only SELECTs on project `green-term-97168878`,
branch `br-raspy-sky-abvs8lq9` (`lms-ideal-architecture`), database `neondb`.
No learner rows were read and no database changes were made. Exact column types,
defaults, nullability, named constraints, validation and index definitions are in
`reading_workspaces.contract.json`. DDL is a proposal in
`reading_workspaces.proposal.sql`, deliberately outside the migration graph.

Owner: `neondb_owner`. RLS and forced RLS are disabled. Table ACL is NULL
(owner/default privileges); no custom triggers were returned. The only index is
the unique btree primary key `(account_id, component_ref, document_version)`.
The account FK deletes notebooks on account deletion (`ON DELETE CASCADE`).
There is no component FK and no database-maintained revision history table.
All eight columns are NOT NULL. PostgreSQL exposes named NOT NULL constraints;
their exact names are retained in the catalogue snapshot.

Application ownership uses the authenticated login account ID, never a submitted
account ID. `learner_self_only` rejects staff/admin and other learners. Component
assignment/visibility is checked before notebook access. PUT also requires the
existing XMLHttpRequest header. Every read/update includes all three key fields.
First writes use ON CONFLICT DO NOTHING; edits compare revision, increment once,
and return 409 on conflict. Server timestamps remain authoritative. The endpoint
does not write `preferences`. Display preferences are device-local and account
scoped. Different authored versions keep separate rows; editing notes changes
the current revision, not an append-only history. This task does not claim an
unimplemented historical revision reader.

For future environments, the DB team should approve ownership/grants and include
the proposal in its established provisioning mechanism. A fresh installation
must have the existing login identity table and Learner schema before creation.
An existing installation must compare catalogue metadata and adopt this exact
table; drift is an explicit deployment blocker, never an IF NOT EXISTS success.
Validate JSON constraints, account FK, CAS revision conflicts and preservation of
existing rows on a disposable cluster before rollout. Rollback application code
without dropping the table or deleting notes. No migration, fake migration,
deployment bookkeeping, grants or database write was performed in ST-07B.

PDF capability gap: canonical component attachments expose URL, filename, size
and MIME type, without a verified content digest or immutable storage version.
Notebook operations now refuse unversioned file-backed/embedded PDF readings
with `document_version_unsupported`. Reading/completion remain available and old
notebook rows are preserved. A future trusted attachment version contract needs
DB/storage ownership review; hashing a URL is not a content version.

Legacy browser storage: `kbc-reading:<component>:...` has no owner provenance.
It is left untouched and unread. No automatic reassignment is safe. New keys
use `kbc-reading:v2:account:<login account id>:<encoded component>:<suffix>`.
Both views share the same preference implementation and existing preference
values. Staff/admin changes are in-memory only. Account switching remounts the
reading/attachment state so an old highlight cannot be saved under a new owner.
