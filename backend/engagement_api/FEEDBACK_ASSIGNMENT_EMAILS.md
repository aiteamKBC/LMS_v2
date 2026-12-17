# Feedback assignment emails

New authenticated recipients receive a link to the assigned form. The worker uses KBC Quality Support for `From` and `Reply-To`. Post-event learners enter the queue when staff publish. The existing guest Post-event, Online Event and Event RSVP invitation actions continue to use their own delivery and personal links.

## Live Sessions Feedback

Each lecture produces an individual email for each newly assigned learner once the lecture has ended, attendance is finalized, and the form is available. The email identifies the lecture and links to its exact form. The normal activation cutoff and per-assignment send states apply.

Staff can check email status for every form type under **Reports → Feedback → Forms → Assigned**. The MCM lists show the status in both **By coach** and **Daily assignments**. In event reports, guest invitations and RSVP invitations use their invitation receipts, and LMS assignment notifications use their own send records. **Sent** records acceptance by the email provider, with the time shown in London time.

## Activation

Migration `0020_feedback_assignment_notices` adds the queue without enqueuing records. Web startup does not launch a mail worker. After approval, apply the migration to the verified LMS database before enabling web producers or starting the worker. Verify that the worker role can read and reconcile the Review change outbox and read the enrolment and login identities.

- Set `FRONTEND_URL` to the HTTPS LMS origin.
- Set `FEEDBACK_ASSIGNMENT_EMAILS_START_AT` to the agreed activation instant in ISO 8601 with a timezone offset. Assignments and automated source events predating that instant do not generate mail. Keep the cutoff consistent across processes when resuming the same rollout.
- Set `FEEDBACK_ASSIGNMENT_EMAILS_ENABLED=true` for the web and worker processes. Leaving this unset disables the new producers and dispatcher.
- Use the established dedicated Quality Microsoft Graph configuration when available. Start one managed worker using `python manage.py process_feedback_assignment_emails --send --watch` from `backend` only after send approval. The explicit `--send` flag is required. No scheduler or service is installed by this change.

The worker polls recent pending Aptem Review changes in bounded batches and runs the existing module checkpoint reconciliation every 15 minutes by default. The worker reports counts without recipient addresses or links. Stop it and disable the setting to pause delivery. Review `failed` and `uncertain` rows before any manual recovery. An unknown Graph outcome may already have been accepted, so the worker never retries it automatically. A successful send entry records Graph acceptance.
