-- Risk assessments of qualification systems (HVAC and the rooms it serves, LAF units, utilities, storage areas): the same
-- record, numbering, versioning and approval as instrument assessments, scored by failure mode (FMEA) instead of a
-- single severity x occurrence x detectability. The overall scores kept on the row are those of the highest-RPN mode.
ALTER TABLE risk_assessments ADD COLUMN kind text NOT NULL DEFAULT 'instrument' CHECK (kind IN ('instrument', 'system'));
-- [{key, mode, effect, cause, controls, tests: [test codes], severity, occurrence, detectability, action}]
ALTER TABLE risk_assessments ADD COLUMN failure_modes jsonb NOT NULL DEFAULT '[]'::jsonb;
