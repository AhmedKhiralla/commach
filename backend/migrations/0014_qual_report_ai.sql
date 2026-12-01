-- ComMach: AI reading of contractors' requalification reports into the results grid.
ALTER TABLE ai_suggestions DROP CONSTRAINT ai_suggestions_kind_check;
ALTER TABLE ai_suggestions ADD CONSTRAINT ai_suggestions_kind_check
  CHECK (kind IN ('nameplate', 'import_mapping', 'certificate', 'manual', 'impact', 'risk', 'qual_report'));
