-- ComMach: an out-of-tolerance calibration result can also open a deviation (company setting), linked to its impact
-- assessment. Such a deviation is closed only after the impact assessment is approved.
ALTER TABLE deviations ADD COLUMN kind text NOT NULL DEFAULT 'overdue' CHECK (kind IN ('overdue', 'oot'));
ALTER TABLE deviations ADD COLUMN impact_id uuid REFERENCES impact_assessments(id);
CREATE INDEX deviations_impact_idx ON deviations (impact_id) WHERE impact_id IS NOT NULL;
