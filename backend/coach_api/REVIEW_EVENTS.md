# Review notifications and learner follow-up

The dedicated coach-jobs command continues checking MCM and Progress Review bookings
on its existing schedule. It also registers meeting-scoped subscriptions before the
booked session when the calendar and review source identify one Teams meeting.
A verified callback queues a check for the exact booking fingerprint. Changes to the
booking invalidate queued hints. A callback cannot sign a review, publish a draft,
supply a transcript or choose an email recipient.

The existing automatic summary uses the saved Teams transcript when available.
For a recording without a transcript, the worker can use already saved Teams captions
if every recording part matches the calendar occurrence, owner, meeting and published
coaching asset. The draft identifies this source. There is no new audio upload or
speech service. Missing text does not bypass signature or answer requirements.

## Deployment

1. Verify the database and restore point. Apply the additive coach_api migration
   0043 after 0042 and engagement_api 0025. All new switches start disabled.
2. Deploy the reviewed main image. Verify coach-jobs, the API and the Graph validation
   route. Set the singleton origin in "Coach".review_automation to the verified LMS
   HTTPS origin and enable graph_on. Compare review_watch with eligible bookings.
   Only verified meetings should have both subscriptions. Shared or unlinked meetings
   remain on the existing reconciliation path. Inspect review_events for pending work.
3. Preview the learner candidate query against the intended dates and review the
   distinct learner counts. Set activated_at to the activation instant, mail_from to
   seven days earlier for the approved catch-up and next_mail to the current time.
   Keep these timestamps fixed through restarts. Leave general assignment flags alone.
4. Check review notices grouped by state and learner. The delivery is claimed durably
   before the email transport. An unknown outcome stays uncertain and needs provider
   verification. Learners see links to their own authenticated workspace. No meeting
   transcript, attachment or unsigned draft is included in the email.

## Rollback

Clear mail_from and graph_on on the singleton. Keep delivery receipts, activation
timestamps, existing signatures and the additive schema. The previous scheduling and
manual session check paths continue. Allow unused provider subscriptions to expire.
Use the reviewed deployment procedure for an application rollback.
