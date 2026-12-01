-- Requalification: every test of a task has its own record — when it was done, by whom (in-house or a contractor),
-- the report that holds it — and its own electronic signature. A signed test is frozen: its record and results cannot
-- change until it is reopened with a reason. The task is completed once every test that was done is signed.

CREATE TABLE qual_test_records (
  id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id         uuid NOT NULL REFERENCES tenants(id),
  task_id           uuid NOT NULL REFERENCES tasks(id),
  test_id           uuid NOT NULL REFERENCES qual_tests(id),
  performed_date    date,
  performer         text NOT NULL DEFAULT 'internal' CHECK (performer IN ('internal', 'external')),
  vendor_id         uuid REFERENCES vendors(id),
  performed_by_name text,
  report_no         text,
  report_file_id    uuid REFERENCES files(id),
  remarks           text,
  status            text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'signed')),
  verdict           text CHECK (verdict IN ('pass', 'fail')),
  signature_id      bigint REFERENCES signatures(id),
  signed_at         timestamptz,
  signed_by         uuid,
  signed_by_name    text,
  source            text NOT NULL DEFAULT 'normal' CHECK (source IN ('normal', 'demo', 'migrated')),
  created_at        timestamptz NOT NULL DEFAULT now(),
  created_by        uuid,
  updated_at        timestamptz NOT NULL DEFAULT now(),
  updated_by        uuid,
  UNIQUE (task_id, test_id),
  CHECK (performer = 'internal' OR vendor_id IS NOT NULL OR status = 'open' OR source <> 'normal'),
  CHECK (status = 'open' OR (performed_date IS NOT NULL
                             AND (source <> 'normal' OR (verdict IS NOT NULL AND signature_id IS NOT NULL))))
);
CREATE INDEX qual_test_records_task_idx ON qual_test_records (task_id);

-- a signed record changes only by being reopened (back to open, signature cleared); never deleted
CREATE OR REPLACE FUNCTION cm_qual_record_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF coalesce(cp_setting('app.status_change'), '') = 'demo' THEN
    RETURN coalesce(NEW, OLD);
  END IF;
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'A test record cannot be deleted' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF TG_OP = 'UPDATE' AND OLD.status = 'signed' AND NOT (NEW.status = 'open' AND NEW.signature_id IS NULL
       AND NEW.performed_date IS NOT DISTINCT FROM OLD.performed_date AND NEW.performer = OLD.performer
       AND NEW.vendor_id IS NOT DISTINCT FROM OLD.vendor_id AND NEW.performed_by_name IS NOT DISTINCT FROM OLD.performed_by_name
       AND NEW.report_no IS NOT DISTINCT FROM OLD.report_no AND NEW.report_file_id IS NOT DISTINCT FROM OLD.report_file_id
       AND NEW.remarks IS NOT DISTINCT FROM OLD.remarks) THEN
    RAISE EXCEPTION 'A signed test cannot be changed; reopen it first' USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER qual_test_records_guard BEFORE UPDATE OR DELETE ON qual_test_records FOR EACH ROW EXECUTE FUNCTION cm_qual_record_guard();
CREATE TRIGGER qual_test_records_child_guard BEFORE INSERT OR UPDATE OR DELETE ON qual_test_records FOR EACH ROW EXECUTE FUNCTION cm_task_child_guard();
CREATE TRIGGER qual_test_records_stamp BEFORE INSERT OR UPDATE ON qual_test_records FOR EACH ROW EXECUTE FUNCTION cp_stamp();
CREATE TRIGGER qual_test_records_audit AFTER INSERT OR UPDATE OR DELETE ON qual_test_records FOR EACH ROW EXECUTE FUNCTION cp_audit_row();
ALTER TABLE qual_test_records ENABLE ROW LEVEL SECURITY;
CREATE POLICY qual_test_records_tenant ON qual_test_records USING (cp_tenant_only(tenant_id)) WITH CHECK (cp_tenant_only(tenant_id));
REVOKE ALL ON qual_test_records FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE ON qual_test_records TO commach_app;

-- the results of a signed test are frozen with it
CREATE OR REPLACE FUNCTION cm_qual_signed_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE r record;
BEGIN
  IF coalesce(cp_setting('app.status_change'), '') = 'demo' THEN
    RETURN coalesce(NEW, OLD);
  END IF;
  r := coalesce(NEW, OLD);
  IF EXISTS (SELECT 1 FROM qual_test_records q WHERE q.task_id = r.task_id AND q.test_id = r.test_id AND q.status = 'signed') THEN
    RAISE EXCEPTION 'The results of a signed test cannot be changed; reopen the test first' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF TG_OP = 'UPDATE' AND (OLD.task_id, OLD.test_id) IS DISTINCT FROM (NEW.task_id, NEW.test_id) AND EXISTS (
       SELECT 1 FROM qual_test_records q WHERE q.task_id = OLD.task_id AND q.test_id = OLD.test_id AND q.status = 'signed') THEN
    RAISE EXCEPTION 'The results of a signed test cannot be changed; reopen the test first' USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN coalesce(NEW, OLD);
END $$;
CREATE TRIGGER qual_results_signed_guard BEFORE INSERT OR UPDATE OR DELETE ON qual_results FOR EACH ROW EXECUTE FUNCTION cm_qual_signed_guard();

-- tasks recorded before this change: one record per test that has results, carrying the task's date, performer and
-- report; a completed task's tests count as signed by its completion signature
SELECT set_config('app.status_change', 'demo', true);
INSERT INTO qual_test_records (tenant_id, task_id, test_id, performed_date, performer, vendor_id, performed_by_name, report_no,
                               report_file_id, status, verdict, signature_id, signed_at, signed_by, signed_by_name, source)
SELECT DISTINCT ON (q.task_id, q.test_id) t.tenant_id, t.id, q.test_id, t.performed_date, t.performer,
       CASE WHEN t.performer = 'external' THEN t.vendor_id END, t.performed_by_name, t.certificate_no, t.certificate_file_id,
       CASE WHEN t.status = 'completed' THEN 'signed' ELSE 'open' END,
       CASE WHEN t.status = 'completed' AND t.verdict = 'pass' THEN 'pass' END,
       CASE WHEN t.status = 'completed' THEN t.signature_id END,
       CASE WHEN t.status = 'completed' THEN t.completed_at END,
       CASE WHEN t.status = 'completed' THEN t.completed_by END,
       CASE WHEN t.status = 'completed' THEN t.completed_by_name END, 'migrated'
  FROM qual_results q JOIN tasks t ON t.id = q.task_id
 WHERE t.kind = 'qualification' AND t.status <> 'cancelled'
 ORDER BY q.task_id, q.test_id;
SELECT set_config('app.status_change', '', true);
