# Architecture release: operational prerequisites

Status: **BLOCKED for external release**. Local source/test corrections do not
provide deployment approval, remote CI evidence or an isolated staging target.
The Architecture preflight intentionally stops before AWS credentials, schema
jobs or promotion. There is no environment-variable bypass or fabricated receipt.

## Candidate and synthetic verification

- Candidate detection uses the checked-in architecture acceptance profile or the
  normalized calendar reader. Omitting the profile cannot select legacy DDL.
- Required selection: `python -B -I backend/phase1f_tests/image/run_release_acceptance.py`
  with `--backend`, `--frontend`, and `--static` in separate required matrix jobs.
  Do not use subset switches for acceptance. The profile documents exclusions;
  deferred/blocked tests are not passing tests.
- CI must receive reviewed immutable images corresponding to the existing local
  Python, PostgreSQL and frontend verification images through an approved artifact
  and digest-verification route. The runner does not pull/build missing images.
  A fresh hosted runner currently lacks those images and must fail closed.
  No self-hosted runner, registry credentials or image provisioning is assumed.
- The existing general frontend suite is also blocking. Any genuine older failure
  must be triaged; it must not be hidden by `continue-on-error` or silent skips.
- Repository owners must confirm required remote checks, reviewers, protections,
  the exact merged candidate and actual CI results. No such approval is recorded here.

## Database and environment

- `aws-staging` is a label, not proof of isolation. Resolve the actual account,
  cluster, services, task definitions, secret references and database targets.
  Do not print credential values.
- Review every default/optional database alias and direct driver connection,
  startup hooks and application/worker read/write paths before starting staging.
- Architecture uses the existing normalized calendar schema and forbids migrations.
  Its future approved target check must be bounded metadata-only, read-only and
  verified before startup. It must not require removed `calendar_policy` physical
  columns, invoke MigrationExecutor, provision schema or fingerprint business rows.
- The historical additive gate remains only for explicitly classified older
  non-Architecture artifacts; this is not new permission to execute it.
- Staging smoke actions that write synthetic records need an explicitly approved
  disposable target. Real database operations and provider calls remain prohibited.

## Workers, schedules and rollback

- Inventory all ECS services: the existing rollout/recovery restarts the cluster's
  services, including workers. Confirm each uses the intended compatible release
  image and expected task command; service discovery is not proof of compatibility.
- Inventory scheduled application tasks and their immutable image/configuration.
  ECS service restart does not update standalone scheduled task definitions.
  In particular the Aptem scheduled workflow performs `--apply --all`; do not run
  or treat its environment label as isolation. Calendar/Teams/mail/Bunny effects
  need explicit reviewed staging suppression and separate live-operation approval.
- Before frontend upload, the existing S3 CLI now requires a complete local copy
  of the dedicated static frontend bucket, including a nonempty index.html.
  Verify bucket ownership, object size, runner capacity, metadata expectations
  and access permissions before relying on this backup.
- Upload intent precedes asset and HTML writes. On failure, recovery attempts both
  backend/service image rollback and full frontend restoration; one failure does
  not suppress the other. It reports incomplete recovery. Old assets are restored
  before HTML; unused new assets are retained. No S3 deletion or database rollback.
- Keep the previous immutable backend image/task configurations and complete
  frontend artifact outside the ephemeral job before enabling deployment. Runner
  loss/cancellation can destroy the local backup; automated atomic switching or
  durable backup infrastructure is not assumed. Verify a manual recovery procedure.
- Coordinate scheduled-task rollback with the release owner; no scheduler mutation
  was added. Recheck API, worker and critical role/workflow health after recovery.
- Application rollback does not reverse business records, restore databases or
  undo schema changes. None of those actions is authorized.

A separately reviewed operational change may replace the fail-closed Architecture
preflight only after this evidence and explicit staging/deployment approvals exist.
