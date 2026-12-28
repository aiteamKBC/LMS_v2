# Learner satisfaction in Engagement

Use Reports → Feedback → Satisfaction for the completed responses assigned to the signed-in staff account. The list shows the Communication Centre case reference, source, UK completion time, score and follow-up status. A negative or neutral rating opens a local follow-up. A reviewer can mark it reviewed and reopen it. Neither action updates the original case, sends email or creates a Quality ticket.

## Release

1. Confirm the LMS primary, recovery point and absence of the new table. Apply `backend/sql/2026-12-18_learner_satisfaction.sql` once in a transaction after review and merge, before the new UI goes live. Verify constraints and index. If application rollback is needed, retain this additive table and its history.
2. Identify the intended active staff account in the LMS. Use a read-only transaction in the authorised Communication Centre database. Stream the JSON array below into `python manage.py import_learner_satisfaction --assigned-login-id ID --expected-count COUNT` from the backend directory. Verify the count against the approved export. Use a protected pipe and keep the export, connection details and comments out of logs and files.
3. Compare the source and inbox totals by call flag and score. Verify the assigned account has access, other staff see no assigned records and a replay inserts zero rows. An existing event whose content or owner differs stops the import for review.

This is an explicit snapshot. Source corrections and archival need reconciliation by the data owner. The inbox does not substitute AI scores for the original answers. The primary key identifies one completion event even if a case has more than one event.

```sql
SELECT coalesce(jsonb_agg(x.response), '[]'::jsonb)
FROM (
SELECT jsonb_build_object(
 'event_id',e.id,'case_id',e.ticket_id,'completed_at',e.data->>'completed_at',
 'via_call',case when e.call_id is not null and coalesce(e.data->>'without_call','false')='false' and e.data->>'call_id'=e.call_id::text then true when e.call_id is null and e.data->>'without_call'='true' and e.data->>'call_id' is null then false end,
 'rating',e.data->'score','answers',jsonb_strip_nulls(jsonb_build_object('note',e.data->'note','problem',e.data->'problem','agreed_action',e.data->'agreed_action','tutor',e.data->'tutor','coach',e.data->'coach','curriculum',e.data->'curriculum','tutor_rating',e.data->'tutor_rating','coach_rating',e.data->'coach_rating','curriculum_rating',e.data->'curriculum_rating'))) AS response
FROM public.callcenter_event e
JOIN public.callcenter_case t on e.ticket_id=t.id
WHERE t.source_type='learner_satisfaction'
  AND e.kind='learner_feedback_completed'
  AND NOT t.archived
ORDER BY e.id
) x;
```
