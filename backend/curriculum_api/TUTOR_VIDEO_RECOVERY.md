# Tutor video recovery

The scheduled session worker owns recovery and publication. An operator or
incident agent repairs and releases code; it must not run a local encoder,
upload a recording, or call the publisher to claim that the automatic flow works.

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
