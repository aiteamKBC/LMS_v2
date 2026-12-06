-- rollback/rollback.sql
-- NOT part of the run order. Run only to bring the three views back after 02_apply.sql.
--
-- Definitions captured with pg_get_viewdef from dev (lms-ideal-architecture) on
-- 2026-12-06. The views had owner neondb_owner, no grants and no comments, so
-- creating them as neondb_owner restores them exactly. After running, the md5
-- values from 01_preflight_readonly.sql query 1 should match again.
--
-- lineage first: the other two are built on it.

BEGIN;

CREATE OR REPLACE VIEW curriculum.component_learning_lineage AS
 SELECT c.id AS component_id,
    c.title AS component_title,
    c.type AS component_type,
    c.expected_otjh,
    c.points,
    COALESCE(( SELECT jsonb_agg(jsonb_build_object('id', km.id, 'ksb_id', (((((lower(s.standard_ref) || '-v'::text) || replace(s.standard_version, '.'::text, '-'::text)) || '-'::text) || s.id::text))::character varying(255), 'ksb_code', s.ksb_code, 'description', s.ksb_description, 'classification', km.classification, 'weight', km.weight, 'weight_class', km.weight_class, 'source_type', km.source_type, 'source_id', km.source_id) ORDER BY km.id) AS jsonb_agg
           FROM curriculum.ksb_component_mappings km
             JOIN curriculum.ksb_standard_definitions s ON s.id = km.standard_ksb_id
          WHERE km.component_id::text = c.id::text), '[]'::jsonb) AS ksb_mappings,
    c.reflection_required,
    c.workplace_evidence_required,
    c.tutor_validation_required,
    NULL::timestamp with time zone AS component_deleted_at,
    NULL::character varying(255) AS component_deleted_by,
    NULL::character varying(255) AS component_deleted_via_parent,
    w.id AS week_id,
    w.week_number,
    w.title AS week_title,
    NULL::timestamp with time zone AS week_deleted_at,
    NULL::character varying(255) AS week_deleted_via_parent,
    m.module_catalogue_id,
    m.title AS module_title,
    m.group_id,
    g.group_name::character varying(255) AS group_name,
    m.cohort_id,
    ch.cohort_name::character varying(255) AS cohort_name,
    m.programme_id,
    p.name AS programme_name,
        CASE
            WHEN p.programme_id IS NULL THEN false
            ELSE lower(btrim(p.status::text)) IS DISTINCT FROM 'active'::text
        END AS programme_is_archived,
    NULL::timestamp with time zone AS programme_deleted_at,
    c.status::text = 'inactive'::text OR w.status::text = 'inactive'::text OR m.status::text = 'inactive'::text OR g.status::text = 'inactive'::text OR ch.status::text = 'inactive'::text OR p.programme_id IS NOT NULL AND lower(btrim(p.status::text)) IS DISTINCT FROM 'active'::text AS is_deleted,
    p.status AS programme_status
   FROM curriculum.components c
     LEFT JOIN curriculum.weeks w ON w.id::text = c.week_id::text
     LEFT JOIN curriculum.modules m ON m.module_catalogue_id::text = c.module_catalogue_id::text
     LEFT JOIN curriculum.groups g ON g.group_id::text = m.group_id::text
     LEFT JOIN curriculum.cohorts ch ON ch.cohort_id::text = m.cohort_id::text
     LEFT JOIN curriculum.programmes p ON p.programme_id::text = m.programme_id::text;

CREATE OR REPLACE VIEW curriculum.component_learning_summary AS
 SELECT lineage.component_id,
    lineage.component_title,
    lineage.component_type,
    lineage.expected_otjh,
    lineage.points,
    lineage.ksb_mappings,
    lineage.reflection_required,
    lineage.workplace_evidence_required,
    lineage.tutor_validation_required,
    lineage.component_deleted_at,
    lineage.component_deleted_by,
    lineage.component_deleted_via_parent,
    lineage.week_id,
    lineage.week_number,
    lineage.week_title,
    lineage.week_deleted_at,
    lineage.week_deleted_via_parent,
    lineage.module_catalogue_id,
    lineage.module_title,
    lineage.group_id,
    lineage.group_name,
    lineage.cohort_id,
    lineage.cohort_name,
    lineage.programme_id,
    lineage.programme_name,
    lineage.programme_is_archived,
    lineage.programme_deleted_at,
    lineage.is_deleted,
    COALESCE(sum((mapping.value ->> 'weight'::text)::numeric), 0::numeric) AS ksb_weight_total,
    count(mapping.value) AS ksb_mapping_count,
    COALESCE(jsonb_agg(mapping.value ORDER BY (mapping.value ->> 'code'::text)) FILTER (WHERE mapping.value IS NOT NULL), '[]'::jsonb) AS component_ksb_mappings
   FROM curriculum.component_learning_lineage lineage
     LEFT JOIN LATERAL jsonb_array_elements(COALESCE(lineage.ksb_mappings, '[]'::jsonb)) mapping(value) ON true
  GROUP BY lineage.component_id, lineage.component_title, lineage.component_type, lineage.expected_otjh, lineage.points, lineage.ksb_mappings, lineage.reflection_required, lineage.workplace_evidence_required, lineage.tutor_validation_required, lineage.component_deleted_at, lineage.component_deleted_by, lineage.component_deleted_via_parent, lineage.week_id, lineage.week_number, lineage.week_title, lineage.week_deleted_at, lineage.week_deleted_via_parent, lineage.module_catalogue_id, lineage.module_title, lineage.group_id, lineage.group_name, lineage.cohort_id, lineage.cohort_name, lineage.programme_id, lineage.programme_name, lineage.programme_is_archived, lineage.programme_deleted_at, lineage.is_deleted;

CREATE OR REPLACE VIEW curriculum.component_ksb_weighting AS
 SELECT lineage.component_id,
    lineage.component_title,
    lineage.week_id,
    lineage.week_number,
    lineage.week_title,
    lineage.module_catalogue_id,
    lineage.module_title,
    lineage.group_id,
    lineage.group_name,
    lineage.cohort_id,
    lineage.cohort_name,
    lineage.programme_id,
    lineage.programme_name,
    km.id AS mapping_id,
    (((((lower(s.standard_ref) || '-v'::text) || replace(s.standard_version, '.'::text, '-'::text)) || '-'::text) || s.id::text))::character varying(255) AS ksb_id,
    s.ksb_code::character varying(64) AS ksb_code,
    s.ksb_description,
    km.source_type,
    km.source_id,
    km.classification,
    km.weight_class,
    km.weight AS ksb_weight,
    COALESCE(lineage.is_deleted, false) OR COALESCE(km.status::text = 'inactive'::text, false) AS is_deleted
   FROM curriculum.component_learning_lineage lineage
     LEFT JOIN curriculum.ksb_component_mappings km ON km.component_id::text = lineage.component_id::text
     LEFT JOIN curriculum.ksb_standard_definitions s ON s.id = km.standard_ksb_id;

COMMIT;
