# Recording worker reliability

The existing `process_session_results --scheduled` worker discovers recordings
and drains saved imports. A saved tutor import retries independently of the
meeting-series discovery attempt limit. Coaching discovery drains the same retry
mechanism for coach imports. No additional service or schema migration is needed.

## Retry guarantees and limits

- Retry state is durable in `CurriculumVideoImport.scope.recording_retry`.
  Failures use exponential delays from one minute to one hour with bounded
  per-import jitter. A provider's valid `Retry-After` is a floor, including
  delays longer than one hour; the worker persists the deadline rather than
  sleeping with a lease. There is no maximum lightweight import failure count.
  Encoding polls wait one minute. The separate paid encoder has finite attempts.
- The queue selects due work before applying its batch limit. Active leases
  remain untouched; an expired process lease can be recovered after a restart.
- Every retry retains its import identity, original Microsoft source, occurrence,
  destination and any confirmed Bunny GUID. A lost fetch response is reconciled
  through the existing import marker; it never authorizes another fetch POST.
- Publication failure is a visible failed import with its own retry. It does not
  stop the next recording in the batch or fabricate a ready Quality entry.
- Wrong ownership, changed source/version, ambiguous existing Bunny videos and
  cancelled occurrences remain blocked. Retrying cannot make an unsafe identity
  safe; those cases require source/configuration repair or a scoped review.
- A confirmed failed Bunny GUID is retained for repair. Automatic retries do not
  create a replacement original, delete a video, or bypass protected playback.

Coaching metadata CLI commands drain jobs synchronously. They do not start daemon
threads which would disappear at command exit while retaining leases. Web workers
retain their existing request-triggered operation. Checks overdue by an hour are
given one in five claims, oldest first, so they cannot starve fresh lectures.
The remaining claims prioritize expired leases, explicit navigation/new jobs and
recent maintenance; maintenance cycles oldest due rather than refreshing hot rows
indefinitely. Automatic Bunny discovery stays within its existing cutover window;
older history is retained and remains available to authorized web/manual requests.
The tenant-wide concurrency budget and provider backoff remain unchanged.

## Staff and source failures

Automatic discovery uses current active Tutor/Coach staff and login grants.
Disabled accounts retain authorized historical playback. Explicit test staff IDs
can be excluded in the reserved recording identity configuration; a newly added
real staff member does not require a source-code list update.

When a genuine LMS staff address differs from Microsoft, verify the person and
teaching subject first. An administrator may then run
`configure_recording_identity --staff-id ID --microsoft-user-id OBJECT_ID --verified-email ADDRESS`.
The command verifies an enabled tenant Member, mailbox access, current staff
grants and conflicting ownership. It stores a recording-read alias without
changing staff/login emails, meetings, licenses or directory records. A candidate
identity awaiting ownership/subject confirmation must not be an active alias.

Changed occurrences, foreign tenants, inaccessible meetings and transient provider
errors have distinct safe codes. A failed fresh discovery does not erase a saved
ready Bunny recording. Permanent source problems use a daily check, rather than
repeated expensive attempts; they do not prove a meeting was never recorded.
Available Microsoft transcripts retry separately from video publication, with
saved occurrence/correlation checks and without generating paid AI transcripts.

## Operational recovery and cost controls

The Tutors processor has three attempts per pinned revision. After a verified
task-definition or known secret-version change, eligible operational failures can
adopt the new revision only after ECS proves the prior encoder stopped. At most
two revision recoveries are admitted. A new revision receives a fresh ECS
idempotency token; an ambiguous response within that attempt reuses its persisted
token. Privacy, source-integrity and destination reviews never gain this exception.

ECS only guarantees stopped-task descriptions for at least one hour. The existing
loop promptly captures a minimal stop receipt for recent operational failures,
bound to the exact task, definition, region and cluster. A later release can reuse
that witnessed stop after ECS history expires; a new attempt discards the old
receipt. No extra service is needed. An unobserved `MISSING` task, network error
or expired heartbeat is not a stop receipt and cannot authorize a second encoder.
After an outage that loses all available stop evidence, the affected task requires
operator confirmation; claiming automatic recovery in that case would be unsafe.

Prepared-output cache loss or unavailable optional S3 access can fall back to a
new, bounded source-verified processing attempt. A present but mismatched binding,
destination, size or hash remains a privacy/integrity hold. The cache is never an
authorization bypass.

Size the always-running metadata worker independently of the disposable encoder.
The reviewed release helper permits the existing 0.5-vCPU worker to use 1 GiB RAM
while retaining its disk, command and role; it refuses unexpected resource shapes.
Do not shrink the encoder or temporary disk based only on average memory metrics.
Keep cache expiration, encoder concurrency/attempt/deadline bounds and shared-file
deduplication. No additional queue, paid interface endpoint or AI service is
required by these changes.

Reference guidance: [Graph throttling](https://learn.microsoft.com/en-us/graph/throttling),
[ECS idempotency](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/ECS_Idempotency.html),
[bounded retries](https://docs.aws.amazon.com/wellarchitected/latest/framework/rel_mitigate_interaction_failure_limit_retries.html),
and [Fargate pricing and resource minimums](https://aws.amazon.com/fargate/pricing/).

## Microsoft source resolution

The organiser's OneDrive Recordings folder remains the first verified source.
For a channel meeting, the fallback reads the meeting's exact channel thread,
the organiser's joined teams and the channel's `filesFolder`. It scans that
channel folder and its Recordings child, with complete bounded pagination.

Both routes require one MP4 matching the recording's time window and byte size,
matching first/last byte probes, and a DriveItem identity/version recheck. Only a
fresh preauthenticated SharePoint URL is handed to Bunny. No application bearer
token is handed to Bunny, no media file is buffered on AWS, and signed URLs are
not persisted or logged. Permission failures and incomplete scans remain errors.

## Completed coaching calls and later calendar changes

An original completed call can retain its original occurrence after the same
calendar event is rescheduled only when a successful saved original event
snapshot, current Teams meeting identity and fresh Microsoft recording identity
all agree. The new calendar date is not changed. A previously cancelled or
unverified occurrence does not gain this exception.

A recording part outside the scheduled interval needs a fresh complete Graph
recording list, an unchanged target recording and a timed part linked by the
same physical call/correlation identity. A recurring meeting/join URL alone is
not sufficient. Published retained calls are shown at their original occurrence
in their authorised coach's Quality calendar; hours and attendance are untouched.

## Release acceptance

Run the isolated recording/video suites and the existing frontend Teams baseline.
Use the verified disposable PostgreSQL runner for the expanded Teams suites and
`curriculum_api.test_recording_retry_postgres`, including simultaneous claims.
Routine tests mock Microsoft/Bunny and must not use an application database.

After required PR review and merged-main CI/CD, verify the actual deployed image
and process one scoped failed recording at a time. Check its saved GUID, encoding,
protected playback and correct Quality/component projection. Then verify a repeat
pass creates no extra provider object. Mocked tests and source byte probes alone
do not establish a successful deployed transfer.

## Shared originals (owner approved on 2026-11-27)

The same verified Microsoft file now has one durable `recording_media` claim
across coach occurrences and the protected recording libraries. Its key is the
DriveItem identity; a changed version is held for review rather than copied again.
Existing proved originals/in-flight uploads win. A known tutor import is preferred
before a new upload; otherwise a coach original stays in its coach collection.

Every occurrence keeps its own import, meeting identity, access boundary,
transcript and Quality/component projection. A reference must match both its
immutable source receipt and its own saved scope. It reuses the original's actual
library/GUID after protected-player verification. It never moves the original,
retags it for another occurrence, uploads another copy, or overwrites its caption
track. Coach originals retain one resolution up to 720p; an existing shared tutor
lecture keeps its tutor resolutions. New coach collections are still provisioned
normally, including coaches whose shared lectures reference another collection.

The claim protects concurrent workers, retries and late discovery in another
calendar. Existing historical ready originals are not deleted, rewritten or
merged. This does not claim that historical duplicate provider objects have been
removed. Legacy Materials/FreeCourse libraries and their security are unchanged.
