# Feedback assignment emails

New authenticated recipients receive a link to the assigned form. The worker uses KBC Quality Support for `From` and `Reply-To`. Post-event learners enter the queue when staff publish. The existing guest Post-event, Online Event and Event RSVP invitation actions continue to use their own delivery and personal links.

Event invitations reserve the recipient and link before contacting the mail provider. A definitive rejection is eligible for retry. An attempt with no confirmed outcome is marked **Unconfirmed** and excluded from bulk sends and retries, including **Resend all**. Staff can check the sent mailbox using the recipient shown in the event invitation list. Apply `engagement_api/0031_feedback_invitation_uncertain` before deploying these invitation changes.

## Live Sessions Feedback

Each lecture produces an individual email for each newly assigned learner once the lecture has ended, attendance is finalized, and the form is available. The email identifies the lecture and links to its exact form. The normal activation cutoff and per-assignment send states apply.

Staff can check email status for every form type under **Reports → Feedback → Forms → Assigned**. The MCM lists show the status in both **By coach** and **Daily assignments**. In event reports, guest invitations and RSVP invitations use their invitation receipts, and LMS assignment notifications use their own send records. **Sent** records acceptance by the email provider, with the time shown in London time.

## Employer Progress Reviews only

The sender stays off until separately activated. This mode requires the installation's verified manager data. The base employer setup alone does not supply it. Both preview and dispatch check for the external role and identity fields before processing any notices. If any are missing, keep the worker off until the installation has supplied the verified sources. Never give every contact a default manager role. A recipient must have an explicit manager role in enrolment."Employers"."Portal_role" and matching contact, login and Aptem manager addresses.

Use the existing assignment worker with `--employers-only`. Keep `FEEDBACK_ASSIGNMENT_EMAILS_ENABLED` off and stop any general dispatch process across the deployment. In this mode the worker skips learner and module processing and leaves shared Review changes unacknowledged for their own consumer. It uses the assignment notice table from migration `0020` and the Review change table from `0015`. The default and enrolment connections must point to the same LMS PostgreSQL database with access to the Aptem and Coach mirrors.

1. Set `FRONTEND_URL` to the LMS HTTPS origin and configure the dedicated Quality mail app. Set `EMPLOYER_REVIEW_EMAILS_START_AT` on the worker to the agreed timezone-aware ISO 8601 cutoff. Keep that instant unchanged across restarts. The form must have been published by the time of completion.
2. From `backend`, preview the first batch with `python manage.py process_feedback_assignment_emails --employers-only`. This lists an aggregate count and does not assign forms or send mail. The default batch covers up to 25 managers.
3. After release and send approval, run `python manage.py process_feedback_assignment_emails --employers-only --send --watch` as a managed process. It checks every 60 seconds while handling work by default and backs off to at most 15 minutes while idle. Stop this process to pause. The web application does not start it. A retry reserved for this mode stays with it even after a switch to general operation.

An active learner needs a verified line manager whose contact matches Aptem, enrolment, the employer profile and a successfully sent invitation. An account awaiting activation needs an unexpired invitation. The email includes activation guidance only for that account. The worker groups all eligible reviews for one manager per poll and checks each link again before claiming it. Later reviews can generate another email. Existing campaign receipts, completed responses and ambiguous outcomes are excluded. Inspect failed and uncertain requests under **Reports → Feedback → Forms → Assigned** before any recovery. Only definite rejections are retried automatically. A stalled claim becomes uncertain after 15 minutes.

## General assignment activation

Migration `0020_feedback_assignment_notices` adds the queue without enqueuing records. Web startup does not launch a mail worker. After approval, apply the migration to the verified LMS database before enabling web producers or starting the worker. Verify that the worker role can read and reconcile the Review change outbox and read the enrolment and login identities.

- Set `FRONTEND_URL` to the HTTPS LMS origin.
- Set `FEEDBACK_ASSIGNMENT_EMAILS_START_AT` to the agreed activation instant in ISO 8601 with a timezone offset. Assignments and automated source events predating that instant do not generate mail. Keep the cutoff consistent across processes when resuming the same rollout.
- Set `FEEDBACK_ASSIGNMENT_EMAILS_ENABLED=true` for the web and worker processes. Leaving this unset disables the new producers and dispatcher.
- Use the established dedicated Quality Microsoft Graph configuration when available. Start one managed worker using `python manage.py process_feedback_assignment_emails --send --watch` from `backend` only after send approval. The explicit `--send` flag is required. No scheduler or service is installed by this change.

The worker polls recent pending Aptem Review changes in bounded batches and runs the module checkpoint reconciliation every 15 minutes by default. While idle, it doubles the poll interval up to 15 minutes by default and still wakes for the module checkpoint. A page of work or an error returns the worker to its normal polling interval. The worker reports counts without recipient addresses or links. Stop it and disable the setting to pause delivery. Review `failed` and `uncertain` rows before any manual recovery. An unknown Graph outcome may already have been accepted, so the worker never retries it automatically. A successful send entry records Graph acceptance.
