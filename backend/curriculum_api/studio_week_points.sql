CREATE TABLE curriculum.studio_week_points (
    week_id text NOT NULL,
    module_id text NOT NULL,
    points_json jsonb NOT NULL,
    revision integer NOT NULL,
    updated_by bigint NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    CONSTRAINT studio_week_points_pkey PRIMARY KEY (week_id),
    CONSTRAINT studio_week_points_week_module_fk FOREIGN KEY (week_id, module_id)
        REFERENCES curriculum.weeks (id, module_catalogue_id) ON UPDATE RESTRICT ON DELETE RESTRICT,
    CONSTRAINT studio_week_points_module_fk FOREIGN KEY (module_id)
        REFERENCES curriculum.modules (module_catalogue_id) ON UPDATE RESTRICT ON DELETE RESTRICT,
    CONSTRAINT studio_week_points_revision_positive CHECK (revision > 0),
    CONSTRAINT studio_week_points_json_array CHECK (jsonb_typeof(points_json) = 'array'),
    CONSTRAINT studio_week_points_point_limit CHECK (jsonb_array_length(points_json) <= 100)
);
CREATE INDEX studio_week_points_module_idx ON curriculum.studio_week_points (module_id);
