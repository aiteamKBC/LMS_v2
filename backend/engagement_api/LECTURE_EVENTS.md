# Lecture events

The existing session worker processes recording and transcript notices. Meeting creation,
invitations, attendance calculations and video privacy checks remain in their existing paths.
A callback can request a check. It cannot post a response, approve a tutor or publish a video.

## Deployment and recovery

1. Verify the live database, restore point and existing lecture mail cutover. Apply the additive
   engagement migration 0025 after 0024. All switches default to off. Roll out the reviewed image.
2. Check the two exact POST routes under /curriculum_api/lecture-events/. The Graph route must
   echo the decoded validation token as plain text. Invalid notifications must get a rejection.
   Set graph_on on the singleton in "Feedback".lecture_runtime. Inspect subscription coverage
   against the active meeting IDs in the next 72 hours before reducing discovery.
3. Configure queue_name only for an empty, reserved, encrypted queue with a dead-letter queue
   and the session task's SendMessage, ReceiveMessage, DeleteMessage and GetQueueUrl permissions.
   No other consumers may own this queue. Leave queue_name blank to drain the PostgreSQL inbox
   directly. A duplicate key cannot enqueue another job. A failed delivery falls back to the
   saved inbox, including unacknowledged work older than five minutes.
4. Set mail_on to elect one mail worker and wake it on assignments and decisions. Preserve
   lecture_mail_activation. Verify the lease, last_mail and outbox results. A small lease check
   and existing retry timers still run between sweeps.
5. After checking subscriptions, set events_on and next_sweep=now(). Verify last_sweep and the
   four-hour interval to next_sweep. This throttles broad discovery only. Due retries, explicit
   requests, existing video admission control and recovery of abandoned leases continue.
6. For the live teaching library only, supply BUNNY_LIVE_STREAM_READ_ONLY_KEY through the
   service secret store and configure signed v1 callbacks to /curriculum_api/lecture-events/bunny/.
   Preserve any existing webhook. Keep the existing playback verification and retry path.
7. For rollback, clear events_on first to restore legacy scheduled discovery, then clear mail_on
   and queue_name. Clear graph_on to stop renewals and allow subscriptions to expire.
   Do not clear receipts or replay email with an uncertain delivery state. Retain the additive
   schema and the prior image until the rollout is verified.

## Limits

Microsoft notifications describe available files. The order, timing and presence of recording
and transcript events can differ. Meeting-specific transcript subscriptions must be in place
before transcription starts. Ambiguous or untrusted speakers remain visible in Quality. The
existing transcript scoring model selects a clear winner for a handover only when the
duration-weighted score and conservative lead both meet the original cutoffs. These scores
are ranking points. No raw transcript or student address is sent to the queue or another AI.
