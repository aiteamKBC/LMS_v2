# New Tutors recording processing

Scope: new `live_session` imports after the saved activation timestamp. Historical
players and the Coaches recording pipeline retain their existing paths. A coach
covering a Tutors lecture is eligible for lecturer selection in that lecture.

## Flow

Microsoft Graph recording → private temporary download → verified shared-screen
crop and optional lecturer camera → verified MP4 → existing Bunny module collection
→ existing recording publisher/component. No original-video fallback is allowed.

The existing worker admits one CPU task by default. The global configurable
ceiling is six simultaneous tasks, shared across all lectures and scheduler runs.
Each recording retains its own admission lock and idempotent launch token; extra
recordings remain durably waiting until capacity is free. The task is disposable
Fargate (currently 4 vCPU, 8 GiB, 30 GiB disk); it is not an additional always-running service.
FFmpeg, OCR and face matching run locally in that task; no LLM or metered AI API
selects the teacher. Bunny creates the playback qualities after upload.

Frame composition reuses an immutable neutral background template and streams
contiguous frame memory to FFmpeg without a second full-frame byte copy. Every
output frame still owns its pixels; layout checks, face checks, camera evidence,
original audio and full-file verification are unchanged. Increasing concurrency
removes waiting between lectures; it does not itself speed up one recording.

## Lecturer and cover rule

1. Exact Teams attendance email must match an active global staff identity with an
   explicit Tutor or Coach grant, including additional grants and login aliases.
   Generic admin, a scheduled module assignment, Spotlight or Presenter alone does
   not prove teaching identity. Disabled, archived and conflicting identities fail
   this gate. No additional Microsoft directory permission is required.
2. Rank actual attributed transcript speaking time (50 points), sustained turns
   (25), Teams presentation/organizer role (20), and attendance coverage (5).
   These are ranking points, not confidence probabilities or screen-sharing time.
3. Require at least 45 seconds speech, 70 points and a 15-point lead. Evaluate
   five-minute windows each minute; two consecutive wins confirm a handover,
   backdated to the new lecturer's first sustained turn in those windows.
   A trusted cover joining as Attendee can qualify from speaking evidence.
4. Locate the selected lecturer by unique on-screen name and guarded face matching.
   Name labels and all other participant tiles are excluded. Missing/ambiguous
   evidence or camera match yields screen and original audio only. Student audio
   is retained as requested. An unregistered external cover needs an explicit
   staff grant before their camera can be selected automatically.

Before the first share and during interruptions, approved full-speaker and gallery
layouts can show only the verified lecturer's camera. Gallery cell boundaries,
all name-band positions, a unique lecturer name and a single verified face must
agree. A layout or identity ambiguity produces a neutral audio slate. Name reading
first recognizes the known text bands directly, then retries text detection when
the expected name is missing. A bounded cache reuses only exactly matching binary
name pixels; face/change checks still run independently. No fuzzy name match seeds
a face reference. The lecturer plan is calculated for the full recording, including
operator smoke samples, so a short student's discussion does not re-elect them.

The timeline is retained, including the lecturer's opening discussion and student
audio. This does not infer a semantic start of teaching or trim transcript offsets.
Resolution and FPS remain those of the Microsoft source. Encoding uses x264
`veryfast`, CRF 18, four encoder threads and two decoder threads. Before upload,
metadata and a full decode must confirm the original dimensions, FPS and exact
processed frame count. Receipts record these checks and separate gallery coverage.

Attendance does not expose generic Teams screen-sharing duration. Do not invent
that metric or treat attendance duration as time explaining. Selection depends on
the saved transcript being available and correctly correlated with the recording.

## Recovery and limits

- Separate durable job, media creation and parent publication journals prevent
  duplicate CPU attempts and Bunny videos. An ambiguous RunTask reuses its token.
  The child saves its own ECS task ARN before claiming the job.
- The existing scheduled worker reconciles dead task leases independently of the
  original import. Expired heartbeat alone never permits a second running task.
  An unclaimed launch expires after 30 minutes; it then cannot claim the job.
- A separate watchdog terminates the disposable container after ten minutes with
  no processing progress, or six hours total, including blocked native/HTTP I/O.
  Each five minutes of progress rechecks source authorization and destination.
- At most three CPU attempts, delayed transient retries, and immediate review for
  permanent provider/identity/privacy/disk failures limit repeated charges.
  A verified processor/known secret-version update can recover an operational
  failure after proof the previous task stopped, at most twice. It does not
  reopen privacy or source-integrity holds. See `RECORDING_WORKER_RELIABILITY.md`.
- Only after Bunny upload fails is verified output saved in a dedicated private,
  encrypted S3 bucket. The next attempt verifies binding, size and SHA-256, then
  retries upload without downloading or encoding again. Accepted Bunny uploads
  are also recovered directly. Successful normal uploads make no cache copy.
- Cache reuse expires after 24 hours; successful recovery deletes it immediately.
  One-day S3 lifecycle expiry and incomplete-upload abortion are asynchronous
  cleanup backstops. Cache loss can require a bounded full reprocessing attempt.
  Optional-cache access/network failures permit that verified-source fallback;
  a present cache whose binding, destination, size or hash differs stays blocked.
- Approved layouts only; unsupported frames become a neutral slate with audio.
  Fewer than 30 seconds or 50% recognized shared or verified-lecturer content holds
  the video for review. The processor's explicit shared-content policy currently
  permits faces within the share; strict mode holds detected content faces. Neither
  mode permits copying other participant tiles. Size limit
  is 6 GiB and recording-duration limit six hours. Full output is decoded before
  upload. This processing reduces disclosure; it is not a GDPR certification.

Receipt metrics contain durations, byte counts, selection revision and camera
coverage, without names, email addresses, face embeddings or transcript text.

Reviewed visual upgrades retain the most recent ready player while a successor
is processing. Each additional tutor revision verifies the exact previous source,
ownership, hashes and destination; cycles, unknown revisions and detached heads
are rejected, with traversal bounded to eight links. Ordinary library migrations
cannot extend the chain. Existing ready visual revision 1 remains playable after
revision 2 is released. No historical recording is reprocessed automatically.

Each Microsoft recording part keeps its own import identity and existing LMS
placement. This release does not change part duration thresholds or merge parts.
