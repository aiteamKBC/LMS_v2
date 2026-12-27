# Tutor video recovery

The scheduled session worker owns recovery and publication. An operator or
incident agent repairs and releases code; it must not run a local encoder,
upload a recording, or call the publisher to claim that the automatic flow works.

## Lecturer identity, camera evidence and reviewed opening parts

Teaching identity and locating its camera are separate decisions. An explicit
active Tutor/Coach grant or a reviewed recording-scoped visiting-teacher
confirmation is required. Duplicate administrative rows with the
exact same primary mailbox do not cancel that grant; disabled, excluded or
archived identities and aliases spanning different primaries still block it.
These grants are read afresh, including cover staff. A presenter role, display
name or speaking time alone never authorizes a camera. The visual tracker must
then verify that participant's tile in each supported layout. Unknown tiles
remain hidden while shared content and audio continue.

### Visiting teachers and reconnects

An unsigned visitor is not automatically trusted because of their name or
presenter role. After reviewing the original, an active Curriculum or Super
Admin operator may confirm the exact guest IDs for that recording:

```sh
python manage.py approve_new_tutor_recording_guest \
  --import-id <current-ready-import> --expected-video-id <current-video> \
  --source-sha256 <reviewed-original-sha256> --approved-by-staff-id <operator> \
  --participant-name "Visiting Teacher" --participant-id <guest-id> <rejoin-id> \
  --source-reviewed
```

The confirmation creates an immutable audit journal. It grants no LMS account
access and neither queues nor publishes media. It covers only the listed
unsigned identities with the exact same name and eligible teaching roles.
An unconfirmed third identity with that name, a signed-in learner address,
revocation, a disabled operator or changed source/video invalidates it.
Use the existing staff-linked guest command for a teacher who already has an
active teaching grant. Legacy confirmations keep their original requirements.

Verified mailbox reconnects and explicitly confirmed visitor reconnects count
as one speaker, with overlapping speech/attendance intervals counted once.
Unverified names and different confirmed recordings remain separate.

Visual revision `shared-and-verified-speaker-5` requires two consistent named
face observations at least one second apart and within ten seconds before
creating its first reference. A transient layout frame cannot permanently
poison the reference bank. Established references retain the existing face
thresholds and cannot be replaced by an unmatched face. Reviewed visual upgrades
use the existing replacement flow and retain the previous ready player until
the new output, protected playback and publication all verify.

After the new monitor reader is deployed, enable `configure_video_health
--visual-diagnostics`. Leave it off during a mixed-version rollout. This adds
sanitized diagnoses for delivered screen-only tutor outputs with zero camera
coverage; it does not assume that the original camera was on. Known visual
holds and missing cameras may receive one diagnosis per deployed source version
within the existing incident/model budget. This permits a tested PR, never an
identity guess, automatic vision approval or release of held media. Delivery
alone cannot close an unresolved visual diagnosis.
Retained earlier renders receive a separate terminal replacement acknowledgement
only after the existing source/ownership/cycle guards identify a current visual
successor with a valid receipt and positive camera coverage, and its actual
publication, protected playback, component, transcript and captions all verify.
The earlier file is never falsely marked published. A queued replacement cannot
clear the retained player's missing-camera diagnosis. Parents with replacement
links remain reportable beyond the recent-ready window, so a delayed successor
can still acknowledge its original incident. Current heads and active work take
priority over retained parents within the report's existing row/byte limits.
Every selected parent is checked; truncation remains explicit and never closes
an incident by absence.

A failed short part must not silently disappear from a lecture's denominator.
`classify_tutor_prelecture_part` requires a review of the actual source, its
SHA256, the exact following ready video and complete current evidence for the
same meeting/occurrence. Any verified teacher speech retains the part even
below the normal election threshold. A separate immutable source-bound review
only wakes the normal worker; it neither renders nor publishes. That worker
projects an explicit exclusion, retains the original source and never labels
it ready. The archive's existing status remains pending because its schema has
no excluded state; `lmsBunnyRecording.state=excluded` is the authoritative
reviewed classification. The UI explains the excluded opening and counts the
remaining teaching parts. Shared transcripts stay visible. Unknown parts remain
held and count as unresolved; changed source/occurrence/following video invalidates
the review. Projection retries perform no additional encoding or upload.

## Processing fixes

- Teams audio can end before its last video frame. The encoder bounds copied
  audio by the rendered video duration rather than `-shortest`, which otherwise
  removes valid final frames. Dimensions, FPS, frame count and a complete decode
  still have to pass before upload.
- The supported share layouts have the same participant-strip boundary and
  896px content height at 1080p, with top positions 90px or 110px. Both require
  the established black boundaries and camera gap. Unknown layouts stay hidden.
- Missing library credentials in a non-dispatch runtime leave a tutor import
  pending for its configured worker. Missing credentials in the owning worker
  remain an error. Coaches and other upload types retain their existing paths.
- API/background polls defer protected tutor imports before taking their lease
  or changing retry/publication state. Only the dispatcher resumes these imports.
  An uploaded child receipt is reused by the normal transfer and publisher;
  retrying publication does not create another CPU task or upload another video.
- Failed imports retain controlled failure type, stage, runtime, hashed instance
  identity and application code locations. Exception messages, frame locals,
  URLs, secrets and transcript content are not diagnostic fields. A successful
  publication clears the active failure diagnostic.
- Shared upload batches exclude dispatcher-owned tutor rows before applying
  their limit, so those rows cannot starve material/course uploads.
- After output is uploaded, an old exact local missing-credential error can be
  woken once by the configured worker if its keys now exist and the complete
  job/media receipt still matches. Failure counts, GUID and the old deadline are
  retained for audit. Provider cooldowns, active leases, privacy holds and wrong
  destinations cannot use this wake; the normal publisher verifies everything.
  Rejected candidates rotate behind unchecked jobs and wait five minutes before
  another eligibility check, so a damaged receipt cannot monopolize the batch.
- Validation failures retain only allowlisted numeric measurements. Provider
  bodies, signed URLs, names and transcript text are not incident diagnostics.

## Release and resumption

### Reviewed wide presentation

Visual revision `shared-and-verified-speaker-6` adds the wide presentation pane
with a single column of camera tiles. This geometry also occurs in speaker
views, so it is **not** an automatic fallback for unknown frames. Review the
original privately and approve its exact hash only after releasing the fixed
processor:

```sh
python manage.py approve_tutor_recording_layout \
  --import-id <held-import> --source-sha256 <reviewed-original-sha256> \
  --task-definition <active-fixed-processor-ARN> --confirm-wide-share
```

The reserved journal binds the source, original scope, and exact processor. It
does not render, upload, change a player or release a privacy hold. Approve the
existing `shared_content_not_confirmed` revision recovery separately, as below.
The scheduled worker then re-downloads and verifies the source hash, checks
the main presenter's name against the trusted teaching speaker, rejects faces
in the ambiguous main pane on every distinct detector-input frame, and copies
only a separately face-verified teacher tile with all name overlays cropped.
Changed boundaries, a different presenter, source, destination or processor
cannot reuse this approval. Existing share layouts keep their previous policy.

Visual revision `shared-and-verified-speaker-7` retries difficult teaching names
using the same located text band with grayscale strokes preserved. Binarization
can erase a dim letter crossbar and reject the correct presenter. The retry
still requires the exact trusted name and the existing OCR confidence; it does
not accept approximate names. Its separate bounded cache uses exact input
pixels. Main-pane face rejection and independent teacher-face checks remain.

Visual revision `shared-and-verified-speaker-8` checks for a labelled side
camera before a portrait in a presenter pane can seed the teacher reference.
For a full recording of at least two minutes with one elected teaching segment,
a separate decoder samples up to twelve windows. Three single-face observations
at 0, 5 and 30 seconds in one window must each carry a unique exact teacher
label and agree pairwise at the existing face threshold. Reviewed wide layouts
also require a matching presenter and face-free content. Only the confirmed
reference is retained in memory. The renderer still acquires each camera by
name and face. Without corroboration the existing sequential checks apply.

Visual revision `shared-and-verified-speaker-9` recognises a single named
camera above an otherwise empty wide rail. The same presenter and main-pane
face checks apply. When a previously published recording mixes standard and
wide shares, review the original bytes before adding `--confirm-wide-share`
to `rebuild_tutor_recording`. This records a new source review on the fresh
replacement in the same transaction. It requires the verified current player,
expected video ID, source hash and active task definition. An existing layout
review, a revoked approval or an in-flight unreviewed replacement cannot be
overridden. The original recording and its approval status stay unchanged.

An explicit `rebuild_tutor_recording` operation may carry an already reviewed
wide-source approval to its visual replacement in the same transaction. It
requires the completed source receipt, exact original hash, verified ownership
chain and original review. The new journal binds the replacement and current
processor in the same ECS family. Missing or changed reviews stop the queue;
held sources still need their original held-layout review. The current ready
player remains in place until the worker verifies the replacement's publication
and protected playback. A renderer release alone never rebuilds ready files.

Archived artifacts filed under two occurrences are retained with their original
IDs, archive text and blob paths. The sync worker marks only the wrong occurrence
projection as a retained duplicate; current session lists, PDFs, caption matching
and archive work exclude it. Historical authorized file URLs remain readable.

### Processor rollout

1. Merge the reviewed application PR after recording, coach, archive and
   applicable Teams checks pass. Deploy through normal main CI/CD.
2. Release the exact immutable application image through the existing scoped
   `infrastructure/tutor_video_processor` Terraform component and its existing
   `london` state. Never apply the parent infrastructure from an empty state.
3. After verifying that revision, use `configure_tutor_video --enable` with the
   existing private network, global capacity, region and cluster. Preserve the
   original activation time so historical raw imports are not reclassified.
4. When that release fixes an observed post-encode review, explicitly include
   `--recover-review-reason prepared_video_frame_metadata_changed` and/or
   `--recover-review-reason shared_content_not_confirmed`. Approval applies only
   from the previous exact task definition to the newly selected definition.
   If the held result predates that previous revision, use
   `--recover-from-task-definition <exact-old-ARN>` to select its source
   explicitly. The source must have matching held results and belong to the
   fixed release's account, region and ECS family. The current verified target,
   activation date, network and capacity can stay unchanged. This changes only
   the approval; the scheduled worker still proves completion and rechecks media.
   An unrelated deployment is not approval to retry a privacy hold.
5. Older processors did not record `encoder_completed`. Only after reviewing
   their deployed terminal contract may the same release also specify
   `--allow-legacy-encoder-completion`. This accepts an owner-written terminal
   result from the two post-encode checks, which run after FFmpeg has closed.
   It is not an ECS stopped-task receipt and never treats `MISSING` alone as
   proof. A running ECS task, unknown active job or unrelated privacy reason
   cannot use this exception.

On subsequent scheduled passes, the worker retains terminal stop evidence,
adopts the approved processor revision, wakes the existing parent retry without
discarding its failure history, and uses normal admission, upload, playback and
publication checks. It does not mark media ready during recovery. Provider
cooldowns and active leases remain binding. Unconfirmed candidates receive a
five-minute recovery-check delay so other repaired imports can progress.

Recovery remains bounded to two revision recoveries and three attempts per
revision. Genuine privacy holds and exhausted recovery budgets need a reviewed
repair. The unchanged Microsoft original remains available subject to its
provider retention policy.

## Acceptance evidence

Record the deployed commit/image and task definition, old/new job history,
worker-created ECS task, verified frame/decode receipt, Bunny ready state and
matching library/collection/source tags, protected playback, LMS artifact and
component placement, transcript archive and caption result. Check these through
read-only queries. A manually published recording or successful test suite alone
does not demonstrate unattended delivery.

## Sanitized incident automation

The existing session worker can publish a gzip JSON heartbeat into the existing
private app bucket at `_system/video-worker/status-v1.json`, at most once per
five minutes. `configure_video_health --enable` changes only a reserved control
row; reporting defaults to disabled. Report failures never block media work.
Failed discovery/archive retries and stale discovery leases are also counted
before an import exists. These raise operator attention without a model call;
restored discovery is reported separately from confirmed media delivery.
The report contains opaque import hashes, controlled failure categories/code
locations, deployed source hashes and delivery flags. It contains no names,
emails, raw exception bodies, transcript text, source URLs, credentials or media.
One bounded database projection covers up to 1,000 tutor/coach imports. Any row
or byte limit is explicitly reported as incomplete coverage, never success.

`Video worker monitor` on GitHub main polls approximately every 15 minutes
(GitHub scheduling can be delayed). Its OIDC role can read only that one object.
The UTC minute offsets are 9, 24, 39 and 54. Verify a successful run whose event
is `schedule`; an explicit dispatch does not prove recurring operation. If an
active workflow stops scheduling, inspect GitHub's actor/default-branch guidance
and renew its cron through a reviewed commit by an active writer. Do not create
another AWS scheduler or export a GitHub credential as an unreviewed workaround.
Completed `CI/CD` and `Aptem learner synchronization` runs on this repository's
main branch also trigger a health check. These independent completion events
do not change either upstream workflow or establish a guaranteed polling cadence.
The monitor checks out trusted main, never upstream artifacts or a fork's source;
both cleanup and collection reject foreign-repository or other-branch runs.
It groups the same defect across recordings into one labelled GitHub Issue.
Provider/configuration failures and privacy/identity/layout holds do not call a
paid model. Evidenced programming faults from the current owning worker may
request an agent repair; unknown or foreign-runtime diagnostics need an operator.
Known CPU TypeError/KeyError/AttributeError faults are held after their first
attempt, with safe diagnostics, rather than repeatedly paying for the same
encoder failure. A reviewed new processor revision can resume them through the
existing bounded recovery path. No privacy threshold is lowered.

The repair client uses the documented OpenAI Agents API, not the Codex CLI or
Codex GitHub Action. The linked API-credit benefit covers Agents API usage;
do not cancel the benefit or modify organization billing to enable this path.
An explicit synthetic test must still verify the project's access. See
https://developers.openai.com/api/docs/guides/chatgpt-api-credits and
https://developers.openai.com/api/docs/guides/agents-api/quickstart.

The agent has no execution environment, shell, network tools, vaults, AWS,
database, media or GitHub credentials. Its only tool reads bounded slices of
approved worker files from exact Git blobs, never the checkout's local edits,
untracked files or secrets. Calls and source bytes are capped. It proposes a
schema-bound source patch and reports no executed checks. The existing trusted
GitHub workflows run the actual tests; no additional hosted VM is created.
A separate trusted publisher validates
paths, file modes, size and base revision before opening a PR. Candidate CI uses
trusted main workflows and an immutable candidate SHA. Existing tests cannot be
weakened for automatic merging; trusted original retry tests run separately.

Automatic merging is limited to 1–4 bounded numeric edits in the existing pure
`retry_delay` implementation, with its 60/3600-second defaults unchanged and
the provider/header functions unchanged. Full recording/coach, backend,
attachment, applicable Teams and policy checks must pass, plus a separate
read-only exact-head review, with no unresolved native review findings or
requested changes. Any branch protection/ruleset blocks this fast-forward path;
the automation never bypasses it. Main advancing makes the ordinary non-force
push fail or causes revalidation. Main CI/CD is explicitly dispatched afterward.
Automatic merges are separately disabled by default: the operator must enable
`VIDEO_WORKER_AUTO_MERGE_ENABLED=true` to authorize this narrowly defined class
of unattended worker repairs. That scoped opt-in was explicitly requested for
this worker automation; it does not grant interactive agents general permission
to publish changes or override AGENTS.md for unrelated work. Leaving it absent
or false keeps every proposal at a human-reviewed PR. Disable it independently
of monitoring whenever automatic merging is no longer authorized.
Other source fixes require human review. CPU releases additionally require the
reviewed immutable Terraform processor release; the bot has no apply privilege.

The paid-model budget allows at most ten started model jobs per UTC calendar
month, including cancelled/retried jobs and independent reviews, and at most two
repair attempts per incident. This is a run limit, not a guaranteed dollar cap.
Healthy polls make no model requests. Disable `VIDEO_WORKER_MONITOR_ENABLED`
to stop automated proposal/monitor runs; the media worker continues normally.
The application API key is an encrypted GitHub secret
`VIDEO_WORKER_AGENTS_API_KEY`, never a workflow variable or checked-in file. It
needs `api.agents.read`, `api.agents.write` and `api.responses.write`. The
configurable model is `VIDEO_WORKER_AGENT_MODEL` (default `gpt-6.1-sol`). The
key stays in the trusted HTTP client and is never given to the agent.

Each invocation creates one session, requests a 50-cent session spend control,
and checks that the API accepted the limit. This provider control is best effort:
readings may lag, active work may exceed it, and it is not a guaranteed hard cap.
The client also bounds runtime (240 seconds), token readings, source reads and
response sizes. It never blindly repeats session creation. A completed root turn
and validated final output are required; an idle session alone is not success.
Every exit requests cancellation and deletion, with a sanitized lifecycle receipt
retained as a GitHub artifact. `VIDEO_WORKER_AGENT_PROVIDER=agents` enables an
independent monitor job that removes only this integration's sessions owned by
completed main repair/candidate attempts, including cancelled jobs and attempts
superseded by a rerun. Workflow identity accepts GitHub's ref-suffixed paths;
earlier attempts are checked separately before a new session can start. Active or foreign
sessions are untouched; incomplete cleanup coverage fails visibly. A cleanup
failure disables new model dispatch without stopping health collection, and each
model invocation also reconciles older workflow sessions before creating work.

The API uses eligible promotional credit first, then purchased credit. Set a
project spend limit and enable hard enforcement if required; enforcement can lag
slightly. Review the organization's auto-reload setting before unattended usage.
No billing setting or credit benefit is changed by these workflows. A job-count
cap, session spend control or alert does not guarantee promotional-only spending.
See https://help.openai.com/en/articles/9186755-managing-projects-in-the-api-platform.

`VIDEO_WORKER_CODEX_ENABLED` is the retained compatibility name of the AI
readiness switch and is separately disabled by default. It now gates Agents API
proposals and reviews. Enable it only after the exact merged workflow's explicit
synthetic connection test succeeds and the operator's spend controls are ready.
When absent/false, monitoring and incident tracking continue,
but proposals and paid independent reviews do not run, and automatic merging
cannot proceed. Code incidents wait in `ai_unavailable` and may resume after
access is verified. The manually requested `mode=smoke` connection test remains
available while this switch is off. The test must exercise the actual Agents API
source-reader function and cleanup, not merely an ordinary Responses API call.
The old Codex key/model variables are not used by this provider. Never disguise
Codex CLI traffic, bypass an account restriction, or change billing benefits as
part of a repair. This integration uses a separately documented, covered API.

Follow GitHub Issues with label `video-worker-incident` and the Video worker
Actions. PR merge does not close an incident. Every affected recording must
affirmatively show verified publication/playback, correct component placement,
transcript and captions. Missing/truncated report rows cannot close it. The
normal scheduled worker alone resumes processing, upload and publication.
