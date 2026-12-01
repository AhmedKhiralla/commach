-- ComMach: instrument risk assessments.
--   One assessment per asset, versioned. It records what the instrument measures, which products and processes rely on
--   it, what a wrong reading would do, a severity x occurrence x detectability score, the GMP criticality and
--   calibration interval chosen, and the critical parameters (points and tolerances the process needs).
--   QA approves it with an electronic signature; approved versions are frozen and a change is a new version.

CREATE TABLE risk_assessments (
  id                    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id             uuid NOT NULL REFERENCES tenants(id),
  site_id               uuid NOT NULL REFERENCES sites(id),
  asset_id              uuid NOT NULL REFERENCES assets(id),
  number                text NOT NULL,                 -- RA-2026-0001, kept by every version of the asset's assessment
  version               integer NOT NULL DEFAULT 1 CHECK (version > 0),
  status                text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'approved', 'superseded')),
  measures              text,                          -- what it measures or controls
  use_area              text CHECK (use_area IN ('product_contact', 'process_control', 'qc_release', 'environment',
                                                 'utility', 'support', 'non_gmp')),
  products              text,                          -- products, processes and tests that rely on it
  failure_effect        text,                          -- what a wrong reading would do
  controls              text,                          -- other checks that would catch a wrong reading
  severity              smallint CHECK (severity BETWEEN 1 AND 5),
  occurrence            smallint CHECK (occurrence BETWEEN 1 AND 5),
  detectability         smallint CHECK (detectability BETWEEN 1 AND 5),
  severity_reason       text,
  occurrence_reason     text,
  detectability_reason  text,
  criticality           text CHECK (criticality IN ('critical', 'major', 'minor', 'non_gmp')),
  interval_value        integer CHECK (interval_value BETWEEN 1 AND 3650),
  interval_unit         text CHECK (interval_unit IN ('day', 'week', 'month', 'year')),
  parameters            jsonb NOT NULL DEFAULT '[]'::jsonb,   -- [{parameter, points, unit, tolerance, requirement, rationale}]
  rationale             text,                          -- why this criticality and interval (required when they differ from the proposal)
  review_months         integer NOT NULL DEFAULT 36 CHECK (review_months BETWEEN 6 AND 120),
  review_due            date,
  change_reason         text,                          -- why a new version was made
  based_on              uuid REFERENCES risk_assessments(id),
  ai_suggestion_id      uuid REFERENCES ai_suggestions(id),
  approved_signature_id bigint REFERENCES signatures(id),
  approved_at           timestamptz,
  approved_by_name      text,
  source                text NOT NULL DEFAULT 'normal' CHECK (source IN ('normal', 'demo')),
  created_at            timestamptz NOT NULL DEFAULT now(),
  created_by            uuid,
  created_by_name       text,
  updated_at            timestamptz NOT NULL DEFAULT now(),
  updated_by            uuid,
  UNIQUE (tenant_id, number, version),
  CHECK (status = 'draft' OR approved_signature_id IS NOT NULL OR source = 'demo'),
  CHECK ((interval_value IS NULL) = (interval_unit IS NULL))
);
CREATE INDEX risk_assessments_asset_idx ON risk_assessments (asset_id, version DESC);
CREATE UNIQUE INDEX risk_assessments_one_draft ON risk_assessments (asset_id) WHERE status = 'draft';
CREATE UNIQUE INDEX risk_assessments_one_current ON risk_assessments (asset_id) WHERE status = 'approved';

-- An approved assessment is frozen; the only change allowed is being superseded by the next approved version.
CREATE OR REPLACE FUNCTION cm_risk_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    IF OLD.status = 'draft' THEN RETURN OLD; END IF;
    RAISE EXCEPTION 'An approved risk assessment cannot be removed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF OLD.status <> 'draft' THEN
    IF OLD.status = 'approved' AND NEW.status = 'superseded'
       AND (to_jsonb(NEW) - 'status' - 'updated_at' - 'updated_by') = (to_jsonb(OLD) - 'status' - 'updated_at' - 'updated_by') THEN
      RETURN NEW;
    END IF;
    RAISE EXCEPTION 'An approved risk assessment cannot be changed; make a new version' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF NEW.status = 'approved' AND NEW.approved_signature_id IS NULL AND NEW.source <> 'demo' THEN
    RAISE EXCEPTION 'A risk assessment is approved only with an electronic signature' USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER risk_assessments_guard BEFORE UPDATE OR DELETE ON risk_assessments FOR EACH ROW EXECUTE FUNCTION cm_risk_guard();

CREATE OR REPLACE FUNCTION cm_risk_demo_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.source = 'demo' AND coalesce(cp_setting('app.status_change'), '') <> 'demo' THEN
    RAISE EXCEPTION 'Only the demo loader can write demo records' USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER risk_assessments_demo BEFORE INSERT ON risk_assessments FOR EACH ROW EXECUTE FUNCTION cm_risk_demo_guard();

CREATE TRIGGER risk_assessments_stamp BEFORE INSERT OR UPDATE ON risk_assessments FOR EACH ROW EXECUTE FUNCTION cp_stamp();
CREATE TRIGGER risk_assessments_audit AFTER INSERT OR UPDATE OR DELETE ON risk_assessments FOR EACH ROW EXECUTE FUNCTION cp_audit_row();

ALTER TABLE risk_assessments ENABLE ROW LEVEL SECURITY;
CREATE POLICY risk_assessments_tenant ON risk_assessments USING (cp_tenant_only(tenant_id)) WITH CHECK (cp_tenant_only(tenant_id));
REVOKE ALL ON risk_assessments FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE, DELETE ON risk_assessments TO commach_app;

ALTER TABLE ai_suggestions DROP CONSTRAINT ai_suggestions_kind_check;
ALTER TABLE ai_suggestions ADD CONSTRAINT ai_suggestions_kind_check
  CHECK (kind IN ('nameplate', 'import_mapping', 'certificate', 'manual', 'impact', 'risk'));
