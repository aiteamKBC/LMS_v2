# Aptem MCM / PR completion reminders

> **Temporarily unavailable in the normalized Coach schema.**

The former implementation persisted state in
`coaching_completion_session`, `coaching_completion_reminder`, and
`coaching_completion_digest`. Those relations were intentionally retired and
there is no approved replacement persistence contract.

Current runtime behavior is deliberately fail-closed:

- the scheduler command exits without reading or writing reminder state;
- HTTP entry points return a stable `503` unavailable response;
- the frontend explains that completion reminders are temporarily unavailable;
- no table, column, reminder, digest, or inferred completion record is recreated.

Do not schedule `process_coaching_completion_reminders`, restore migration
`0030_coaching_completion_reminders`, or provision the retired relations. A new
persistence design requires a separate architecture decision and migration.

## Preserved business-rule evidence

The removed implementation used the following policy. It is recorded here for
future design work, not as an executable operational procedure:

- Aptem remained the system in which a coach completed the review.
- Reminder stages were 24 and 72 elapsed hours after a verified occurrence end.
- Discovery after 72 hours produced only the final stage.
- A coach received at most one email digest per business day, beginning at
  09:00 in the configured LMS business time zone.
- Reading or dismissing a notification did not complete a session.
- There was no manager escalation, automatic completion, hours/credit change,
  AI/PDF generation, Graph scan, or video access in the reminder job.
- Source associations had to be explicit and unambiguous; titles, names,
  planned dates, missing AI reports, or `completed_date` alone could not prove
  completion or ownership.
- A source failure prevented dispatch. Accepted email transport did not prove
  mailbox delivery, and uncertain delivery was never automatically resent.

Historical delivery claims and signed/review evidence in surviving canonical
relations must not be rewritten or inferred during the temporary shutdown.

## Restoration prerequisite

Restoration requires an approved persistence model, authoritative migration
history, ownership rules based on canonical coach and learner identifiers,
idempotency/dispatch semantics, and regression coverage. It is intentionally
outside the P0 normalized-runtime restoration.
