-- Apply once on the LMS primary, before enabling the Satisfaction tab.
-- The case reference belongs to Communication Centre, not the support portal.
CREATE TABLE "Feedback".learner_satisfaction (
    event_id bigint PRIMARY KEY CHECK (event_id > 0),
    case_id bigint NOT NULL CHECK (case_id > 0),
    assigned_login_id bigint NOT NULL CHECK (assigned_login_id > 0),
    completed_at timestamptz NOT NULL,
    via_call boolean NOT NULL,
    rating smallint NOT NULL CHECK (rating BETWEEN 1 AND 5),
    answers jsonb NOT NULL CHECK (jsonb_typeof(answers) = 'object'),
    reviewed_at timestamptz,
    history jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(history) = 'array'),
    version integer NOT NULL DEFAULT 1 CHECK (version > 0),
    imported_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX learner_satisfaction_inbox
    ON "Feedback".learner_satisfaction (assigned_login_id, completed_at DESC, event_id DESC);
