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

## Visiting lecturers

Apply engagement migration `0026_lecture_visitors` after its dependencies on
the verified LMS database. It creates an empty table. It does not requeue past
lectures or send notices. Until it is applied, the staff-only flow continues.

For an open group lecture where the staff check finds no clear teacher, the
worker can identify a signed-in Teams **Presenter** from the final report.
The presenter must have a unique identity, a valid email, a tenant and user
ID, and no conflicting staff, login or learner match. The existing speaker
score and margin still apply. Each recording must support the same teacher
with a sustained turn, at least 45 seconds of speech while present and more
than half of all timed speech, including unattributed speech in the total.
Conflicting identities and competing teachers stay in the review queue.

The first verified lecture supplies the feedback name for that group. Group-
specific hashes bind the Microsoft identity and email to that decision.
The worker rechecks the evidence on each lecture, even if the display name
changes. A changed email on the same identity, a different identity using
the same email, a disabled binding or a cancelled source requires review.
This process creates no account, grants no permissions and leaves the
attendance register, video processing and mail eligibility rules unchanged.

## Reviewing speakers

Under **Quality → Feedbacks → Review lecturers**, check the recording and open
the lecturer list for that session. **Visiting lecturers from this lecture**
contains signed-in presenters with verified attendance and sustained speech.
The selected name is the feedback label. If the presenter changed their Teams
name, the current display name is also shown. Confirmation remembers the
feedback label for the group and can release eligible email notices.

When multiple active teaching records share a trusted mailbox, the worker
can use a single label only if all names agree with the signed-in speaker
and the teaching evidence passes. An existing review can offer that label as
**Verified staff name**. No account is selected or merged. Differing names
still require staff review. The original **Staff directory** remains available.
The server checks each speaker choice again when saving. Reload the list if
the lecture or identity has changed.
