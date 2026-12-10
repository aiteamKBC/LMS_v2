-- PREPARED ONLY. No query execution authorized by the initial reconciliation task.
-- Count physical storage separately from logical placements. Existing 278 legacy
-- Free links are retained; they are NOT 278 additional logical placements.
-- Before/after legacy counts must stay 5411 Main + 278 Free per supplied audit.
SELECT
 count(*) FILTER (WHERE EXISTS (SELECT 1 FROM curriculum.components c WHERE c.id=l.component_id)) AS main_matches,
 count(*) FILTER (WHERE EXISTS (SELECT 1 FROM curriculum.free_programme_components f WHERE f.id=l.component_id)) AS free_matches,
 count(*) FILTER (WHERE EXISTS (SELECT 1 FROM curriculum.components c WHERE c.id=l.component_id)
                    AND EXISTS (SELECT 1 FROM curriculum.free_programme_components f WHERE f.id=l.component_id)) AS ambiguous_component_ids
FROM curriculum.quiz_component_links l;

-- Intended post-migration logical read contract. Not wired into application.
-- Keep context in the identity key; UNION deduplicates exact legacy duplicates.
-- Free rows come ONLY from the typed table, never legacy + typed UNION ALL.
WITH logical_placements AS (
 SELECT 'main' AS context,l.quiz_id,l.component_id,NULL::timestamptz AS unlinked_at
 FROM curriculum.quiz_component_links l
 JOIN curriculum.components c ON c.id=l.component_id
 WHERE NOT EXISTS (SELECT 1 FROM curriculum.free_programme_components f WHERE f.id=l.component_id)
 UNION
 SELECT 'free',l.quiz_id,l.component_id,l.unlinked_at
 FROM curriculum.quiz_free_component_links l
)
SELECT context,count(*) AS total,
 count(*) FILTER (WHERE unlinked_at IS NULL) AS active,
 count(*) FILTER (WHERE unlinked_at IS NOT NULL) AS historical
FROM logical_placements GROUP BY context;
-- Any ambiguous_component_ids > 0 blocks use of this contract; exclusion above
-- is not an approved repair. Main lifecycle filtering remains its own policy.
