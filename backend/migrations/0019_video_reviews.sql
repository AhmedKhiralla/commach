-- AI reviews of smoke study videos: advice kept with the requalification test. A review is never changed; running it
-- again adds a new one. Key frames of the timeline are kept as files.
CREATE TABLE video_reviews (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id        uuid NOT NULL REFERENCES tenants(id),
  task_id          uuid NOT NULL REFERENCES tasks(id),
  test_id          uuid NOT NULL REFERENCES qual_tests(id),
  subject_key      text NOT NULL,                      -- asset or room id, as in the results grid
  subject_code     text NOT NULL,
  file_id          uuid NOT NULL REFERENCES files(id),
  study_type       text NOT NULL CHECK (study_type IN ('laf_horizontal', 'laf_vertical', 'room_turbulent', 'room_unidirectional')),
  duration_s       numeric,
  frames_used      int,
  model            text,
  overall          text NOT NULL CHECK (overall IN ('consistent', 'questions', 'not_assessable')),
  recorded_outcome text,
  disagreement     boolean NOT NULL DEFAULT false,
  summary          text,
  segments         jsonb NOT NULL DEFAULT '[]'::jsonb,   -- [{from, to, location, observation, assessable, concern, frame_file_id}]
  checklist        jsonb NOT NULL DEFAULT '[]'::jsonb,
  technique        jsonb NOT NULL DEFAULT '[]'::jsonb,
  checks           jsonb NOT NULL DEFAULT '{}'::jsonb,   -- ComMach's own: identity, gauges, dates
  text_read        jsonb NOT NULL DEFAULT '[]'::jsonb,
  created_by       uuid,
  created_by_name  text,
  created_at       timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX video_reviews_task_idx ON video_reviews (task_id, created_at DESC);
CREATE OR REPLACE FUNCTION cm_video_review_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'A video review cannot be changed or deleted; run a new one' USING ERRCODE = 'insufficient_privilege';
END $$;
CREATE TRIGGER video_reviews_guard BEFORE UPDATE OR DELETE ON video_reviews FOR EACH ROW EXECUTE FUNCTION cm_video_review_guard();
CREATE TRIGGER video_reviews_audit AFTER INSERT ON video_reviews FOR EACH ROW EXECUTE FUNCTION cp_audit_row();
ALTER TABLE video_reviews ENABLE ROW LEVEL SECURITY;
CREATE POLICY video_reviews_tenant ON video_reviews USING (cp_tenant_only(tenant_id)) WITH CHECK (cp_tenant_only(tenant_id));
REVOKE ALL ON video_reviews FROM PUBLIC;
GRANT SELECT, INSERT ON video_reviews TO commach_app;
