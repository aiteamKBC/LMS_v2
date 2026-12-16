# Live session feedback by confirmed lecturer

The lecture worker runs independently of the general assignment email switch.
On the deployed ECS API it starts after the first HTTP request, including a
health check. It requires ECS task metadata, an explicit
`FEEDBACK_QUALITY_TICKET_WORKER=true`, an HTTPS `FRONTEND_URL`, learner
feedback enabled and the dedicated Quality mail application. Local and test
runners do not start it. No external service is used for identifying a lecturer.

## Release and pause

1. Verify the target LMS database and restore point. Apply the forward-only
   additions from engagement migrations 0022 and 0023 before rolling out the
   backend. The tables are empty on first installation. The assignment notice
   table from 0020 is required. Check migration history before applying any
   earlier migration to an existing installation.
2. Leave general assignment emails disabled for this rollout. Deploy the
   reviewed application, check service health and verify the actual Quality
   configuration and HTTPS origin. The migration does not opt anyone into mail.
3. At the authorised cutover, insert one row into
   `"Feedback".lecture_mail_activation` with `enabled=true`, `starts_at=now()`
   and `origin` equal to the deployed LMS HTTPS origin without a trailing slash.
   Verify the stored origin, timestamp and enabled flag. A restart must preserve
   that timestamp. A delivery, assignment or lecture starting before the
   cutover is excluded, including historical Quality confirmations.
4. Pause by setting the singleton's `enabled` to false. Already committed
   requests may finish. Keep the row and notice history. Restore the previous
   application build if required. Resume with the original timestamp only if
   lectures during the pause should also be processed.

## Operation

The worker checks the final attendance report, saved speaker timeline and
active teaching identities. It retries missing evidence every five minutes for
up to 24 hours. Ambiguous or conflicting evidence goes to **Quality → Feedbacks
→ Review lecturers**. Only a verified result or an explicit Quality decision
can release a new lecture. Review staff should check the recording first.

Each pass checks up to five eligible recipients. The worker rechecks the
assignment, active learner account, attendance and response status before
claiming a notice. It never reassigns or changes a learner response. The
assignment report shows acceptance by Microsoft as **Sent**. A definite
rejection can be retried with backoff. Investigate **Uncertain** against the
Quality mailbox before any manual follow-up. A timeout is never retried
automatically. The same notice key protects manual and automated deliveries.
