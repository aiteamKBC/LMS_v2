-- Select the saved End-of-Module Learner Feedback template (form 60) for the shared QR.
BEGIN;
SET LOCAL lock_timeout = '5s';

WITH eligible_form AS (
    SELECT f.id, f.form_type, f.title, f.description, f.instructions
    FROM "Feedback".feedback_forms f
    WHERE f.id = 60
      AND f.form_type = 'end_module'
      AND lower(f.title) = lower('End-of-Module Learner Feedback')
      AND f.status = 'published'
      AND f.is_current
      AND (f.start_date IS NULL OR f.start_date <= now())
      AND (f.due_date IS NULL OR f.due_date >= now())
      AND EXISTS (
          SELECT 1 FROM "Feedback".feedback_form_sections s
          JOIN "Feedback".feedback_questions q ON q.section_id = s.id
          WHERE s.form_id = f.id
      )
      AND NOT EXISTS (
          SELECT 1 FROM "Feedback".feedback_form_sections s
          JOIN "Feedback".feedback_questions q ON q.section_id = s.id
          WHERE s.form_id = f.id AND q.question_type = 'photo_upload'
      )
    FOR SHARE OF f
)
INSERT INTO "Feedback".feedback_qr_publications (form_type, form_id, revision, layout)
SELECT f.form_type, f.id, gen_random_uuid(), jsonb_build_object(
    'title', f.title,
    'description', f.description,
    'instructions', f.instructions,
    'sections', COALESCE((
        SELECT jsonb_agg(jsonb_build_object(
            'id', s.id,
            'title', s.title,
            'icon', s.icon,
            'description', s.description,
            'questionsPerDelivery', s.questions_per_delivery,
            'sortOrder', s.sort_order,
            'questions', COALESCE((
                SELECT jsonb_agg(jsonb_build_object(
                    'id', q.id,
                    'type', q.question_type,
                    'text', q.question_text,
                    'required', q.required,
                    'helpText', q.help_text,
                    'sortOrder', q.sort_order,
                    'config', COALESCE((
                        SELECT jsonb_object_agg(c.key, c.value)
                        FROM jsonb_each(q.config) c
                        WHERE c.key IN ('options', 'min', 'max', 'minLabel', 'maxLabel', 'display', 'labels', 'linkLabel', 'linkUrl')
                    ), '{}'::jsonb)
                ) ORDER BY q.sort_order, q.id)
                FROM "Feedback".feedback_questions q
                WHERE q.section_id = s.id
            ), '[]'::jsonb)
        ) ORDER BY s.sort_order, s.id)
        FROM "Feedback".feedback_form_sections s
        WHERE s.form_id = f.id
    ), '[]'::jsonb)
)
FROM eligible_form f
ON CONFLICT (form_type) DO NOTHING;

COMMIT;

SELECT p.form_type, p.form_id, p.layout ->> 'title' AS qr_form_title,
       (f.status = 'published' AND f.is_current
        AND (f.start_date IS NULL OR f.start_date <= now())
        AND (f.due_date IS NULL OR f.due_date >= now())) AS qr_is_open
FROM "Feedback".feedback_qr_publications p
JOIN "Feedback".feedback_forms f ON f.id = p.form_id
WHERE p.form_type = 'end_module';
