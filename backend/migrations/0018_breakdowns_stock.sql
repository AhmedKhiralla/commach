-- Breakdown (corrective) work orders and the spare parts store.
--   work_orders          a breakdown reported by anyone, repaired and signed by the technician, verified by a second
--                        person who returns the asset to service under signature
--   work_order_parts     parts used on a work order (from the store or bought in)
--   spare_parts          the store's catalogue: part, store location, reorder level, compatible equipment
--   stock_movements      append-only ledger of receipts, issues, returns and adjustments; the quantity on hand is
--                        kept by trigger from the ledger and can never go below zero
--   task_parts           a PM task's parts may now come from the store (issued when the task is signed)

-- ---------------------------------------------------------------- spare parts
CREATE TABLE spare_parts (
  id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id      uuid NOT NULL REFERENCES tenants(id),
  site_id        uuid NOT NULL REFERENCES sites(id),
  code           text NOT NULL CHECK (length(trim(code)) > 0),
  name_en        text NOT NULL CHECK (length(trim(name_en)) > 0),
  name_ar        text,
  part_no        text,
  manufacturer   text,
  unit           text NOT NULL DEFAULT 'pcs',
  store_location text,
  min_qty        numeric NOT NULL DEFAULT 0 CHECK (min_qty >= 0),       -- reorder level
  reorder_qty    numeric CHECK (reorder_qty IS NULL OR reorder_qty > 0),
  unit_cost      numeric CHECK (unit_cost IS NULL OR unit_cost >= 0),
  critical       boolean NOT NULL DEFAULT false,                         -- a stock-out stops GMP equipment
  asset_ids      uuid[] NOT NULL DEFAULT '{}',                           -- equipment it fits
  on_hand        numeric NOT NULL DEFAULT 0 CHECK (on_hand >= 0),        -- kept by the ledger trigger
  notes          text,
  active         boolean NOT NULL DEFAULT true,
  source         text NOT NULL DEFAULT 'normal' CHECK (source IN ('normal', 'demo')),
  created_at     timestamptz NOT NULL DEFAULT now(),
  created_by     uuid,
  updated_at     timestamptz NOT NULL DEFAULT now(),
  updated_by     uuid,
  UNIQUE (tenant_id, code)
);
CREATE INDEX spare_parts_site_idx ON spare_parts (site_id);
CREATE INDEX spare_parts_part_no_idx ON spare_parts (tenant_id, lower(part_no));
CREATE TRIGGER spare_parts_stamp BEFORE INSERT OR UPDATE ON spare_parts FOR EACH ROW EXECUTE FUNCTION cp_stamp();
CREATE TRIGGER spare_parts_audit AFTER INSERT OR UPDATE OR DELETE ON spare_parts FOR EACH ROW EXECUTE FUNCTION cp_audit_row();
ALTER TABLE spare_parts ENABLE ROW LEVEL SECURITY;
CREATE POLICY spare_parts_tenant ON spare_parts USING (cp_tenant_only(tenant_id)) WITH CHECK (cp_tenant_only(tenant_id));
REVOKE ALL ON spare_parts FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE ON spare_parts TO commach_app;

-- on_hand changes only through the ledger
CREATE OR REPLACE FUNCTION cm_part_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.on_hand IS DISTINCT FROM OLD.on_hand AND coalesce(cp_setting('app.stock'), '') <> 'ledger' THEN
    RAISE EXCEPTION 'The quantity on hand changes only through stock movements' USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER spare_parts_guard BEFORE UPDATE ON spare_parts FOR EACH ROW EXECUTE FUNCTION cm_part_guard();

CREATE TABLE stock_movements (
  id            bigserial PRIMARY KEY,
  tenant_id     uuid NOT NULL REFERENCES tenants(id),
  part_id       uuid NOT NULL REFERENCES spare_parts(id),
  kind          text NOT NULL CHECK (kind IN ('receipt', 'issue', 'return', 'adjust')),
  qty           numeric NOT NULL CHECK (qty <> 0),                       -- signed: receipts and returns +, issues -
  balance_after numeric NOT NULL,
  ref_type      text CHECK (ref_type IN ('work_order', 'task')),
  ref_id        uuid,
  ref_label     text,
  doc_no        text,                                                    -- delivery note, PO, GRN
  reason        text,
  user_id       uuid,
  user_name     text,
  source        text NOT NULL DEFAULT 'normal' CHECK (source IN ('normal', 'demo')),
  created_at    timestamptz NOT NULL DEFAULT now(),
  CHECK ((kind IN ('receipt', 'return') AND qty > 0) OR (kind = 'issue' AND qty < 0) OR kind = 'adjust'),
  CHECK (kind <> 'adjust' OR reason IS NOT NULL)
);
CREATE INDEX stock_movements_part_idx ON stock_movements (part_id, id DESC);
CREATE INDEX stock_movements_ref_idx ON stock_movements (ref_type, ref_id);

CREATE OR REPLACE FUNCTION cm_stock_move() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE bal numeric;
BEGIN
  IF TG_OP <> 'INSERT' THEN
    RAISE EXCEPTION 'Stock movements cannot be changed or deleted; record a correcting movement' USING ERRCODE = 'insufficient_privilege';
  END IF;
  PERFORM set_config('app.stock', 'ledger', true);
  UPDATE spare_parts SET on_hand = on_hand + NEW.qty WHERE id = NEW.part_id RETURNING on_hand INTO bal;
  PERFORM set_config('app.stock', '', true);
  IF bal IS NULL THEN
    RAISE EXCEPTION 'Unknown spare part' USING ERRCODE = 'foreign_key_violation';
  END IF;
  NEW.balance_after := bal;      -- on_hand >= 0 is enforced by the table's check
  RETURN NEW;
END $$;
CREATE TRIGGER stock_movements_apply BEFORE INSERT OR UPDATE OR DELETE ON stock_movements FOR EACH ROW EXECUTE FUNCTION cm_stock_move();
CREATE TRIGGER stock_movements_audit AFTER INSERT ON stock_movements FOR EACH ROW EXECUTE FUNCTION cp_audit_row();
ALTER TABLE stock_movements ENABLE ROW LEVEL SECURITY;
CREATE POLICY stock_movements_tenant ON stock_movements USING (cp_tenant_only(tenant_id)) WITH CHECK (cp_tenant_only(tenant_id));
REVOKE ALL ON stock_movements FROM PUBLIC;
GRANT SELECT, INSERT ON stock_movements TO commach_app;
GRANT USAGE ON SEQUENCE stock_movements_id_seq TO commach_app;

ALTER TABLE task_parts ADD COLUMN spare_part_id uuid REFERENCES spare_parts(id);

-- ---------------------------------------------------------------- breakdown work orders
CREATE TABLE work_orders (
  id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id           uuid NOT NULL REFERENCES tenants(id),
  site_id             uuid NOT NULL REFERENCES sites(id),
  asset_id            uuid NOT NULL REFERENCES assets(id),
  number              text NOT NULL,
  status              text NOT NULL DEFAULT 'reported'
                        CHECK (status IN ('reported', 'in_progress', 'completed', 'closed', 'cancelled')),
  priority            text NOT NULL DEFAULT 'normal' CHECK (priority IN ('urgent', 'high', 'normal', 'low')),
  -- the report
  symptom             text NOT NULL CHECK (length(trim(symptom)) > 0),
  machine_down        boolean NOT NULL DEFAULT true,
  batch_ref           text,                            -- product / batch in process when it failed
  reported_at         timestamptz NOT NULL DEFAULT now(),
  reported_by         uuid,
  reported_by_name    text,
  -- the repair
  assigned_user_id    uuid REFERENCES users(id),
  started_at          timestamptz,
  started_by_name     text,
  took_out_of_service boolean NOT NULL DEFAULT false,
  failure_category    text CHECK (failure_category IN ('mechanical', 'electrical', 'pneumatic', 'hydraulic', 'instrument',
                                                       'software', 'utility', 'operation', 'wear', 'other')),
  cause               text,
  action_taken        text,
  performer           text NOT NULL DEFAULT 'internal' CHECK (performer IN ('internal', 'external')),
  vendor_id           uuid REFERENCES vendors(id),
  labour_hours        numeric CHECK (labour_hours IS NULL OR (labour_hours >= 0 AND labour_hours <= 10000)),
  finished_at         timestamptz,
  gmp_impact          boolean NOT NULL DEFAULT false,
  gmp_impact_note     text,
  recal_needed        boolean NOT NULL DEFAULT false,
  requal_needed       boolean NOT NULL DEFAULT false,
  post_checks         text,                            -- checks done after the repair (functional test, cleaning, line clearance)
  completed_at        timestamptz,
  completed_by        uuid,
  completed_by_name   text,
  signature_id        bigint REFERENCES signatures(id),
  verified_at         timestamptz,
  verified_by_name    text,
  verify_signature_id bigint REFERENCES signatures(id),
  verify_note         text,
  returned_to_service boolean NOT NULL DEFAULT false,
  deviation_id        uuid REFERENCES deviations(id),
  cancel_reason       text,
  source              text NOT NULL DEFAULT 'normal' CHECK (source IN ('normal', 'demo')),
  created_at          timestamptz NOT NULL DEFAULT now(),
  created_by          uuid,
  updated_at          timestamptz NOT NULL DEFAULT now(),
  updated_by          uuid,
  UNIQUE (tenant_id, number),
  CHECK (status NOT IN ('completed', 'closed') OR (finished_at IS NOT NULL AND action_taken IS NOT NULL
                                                   AND (signature_id IS NOT NULL OR source = 'demo'))),
  CHECK (status <> 'closed' OR verify_signature_id IS NOT NULL OR source = 'demo'),
  CHECK (performer = 'internal' OR vendor_id IS NOT NULL OR status IN ('reported', 'in_progress', 'cancelled'))
);
CREATE INDEX work_orders_asset_idx ON work_orders (asset_id, reported_at DESC);
CREATE INDEX work_orders_open_idx ON work_orders (tenant_id, status) WHERE status IN ('reported', 'in_progress', 'completed');

-- a completed work order is frozen except for its verification; a closed one is frozen
CREATE OR REPLACE FUNCTION cm_wo_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF coalesce(cp_setting('app.status_change'), '') = 'demo' THEN RETURN coalesce(NEW, OLD); END IF;
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'A work order cannot be deleted; cancel it with a reason' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF OLD.status IN ('closed', 'cancelled') THEN
    RAISE EXCEPTION 'A closed work order cannot be changed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF OLD.status = 'completed' AND NOT (NEW.status IN ('closed', 'in_progress')
       AND (to_jsonb(NEW) - 'status' - 'verified_at' - 'verified_by_name' - 'verify_signature_id' - 'verify_note'
            - 'returned_to_service' - 'deviation_id' - 'updated_at' - 'updated_by' - 'signature_id' - 'completed_at'
            - 'completed_by' - 'completed_by_name')
         = (to_jsonb(OLD) - 'status' - 'verified_at' - 'verified_by_name' - 'verify_signature_id' - 'verify_note'
            - 'returned_to_service' - 'deviation_id' - 'updated_at' - 'updated_by' - 'signature_id' - 'completed_at'
            - 'completed_by' - 'completed_by_name')) THEN
    RAISE EXCEPTION 'A completed work order cannot be changed; send it back first' USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER work_orders_guard BEFORE UPDATE OR DELETE ON work_orders FOR EACH ROW EXECUTE FUNCTION cm_wo_guard();
CREATE TRIGGER work_orders_stamp BEFORE INSERT OR UPDATE ON work_orders FOR EACH ROW EXECUTE FUNCTION cp_stamp();
CREATE TRIGGER work_orders_audit AFTER INSERT OR UPDATE OR DELETE ON work_orders FOR EACH ROW EXECUTE FUNCTION cp_audit_row();
ALTER TABLE work_orders ENABLE ROW LEVEL SECURITY;
CREATE POLICY work_orders_tenant ON work_orders USING (cp_tenant_only(tenant_id)) WITH CHECK (cp_tenant_only(tenant_id));
REVOKE ALL ON work_orders FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE ON work_orders TO commach_app;

CREATE TABLE work_order_parts (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES tenants(id),
  work_order_id uuid NOT NULL REFERENCES work_orders(id),
  spare_part_id uuid REFERENCES spare_parts(id),
  name          text NOT NULL CHECK (length(trim(name)) > 0),
  part_no       text,
  qty           numeric NOT NULL DEFAULT 1 CHECK (qty > 0),
  unit          text,
  notes         text,
  created_at    timestamptz NOT NULL DEFAULT now(),
  created_by    uuid,
  updated_at    timestamptz NOT NULL DEFAULT now(),
  updated_by    uuid
);
CREATE INDEX work_order_parts_wo_idx ON work_order_parts (work_order_id);
CREATE OR REPLACE FUNCTION cm_wo_child_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE st text;
BEGIN
  SELECT status INTO st FROM work_orders WHERE id = coalesce(NEW.work_order_id, OLD.work_order_id);
  IF st IN ('completed', 'closed', 'cancelled') AND coalesce(cp_setting('app.status_change'), '') <> 'demo' THEN
    RAISE EXCEPTION 'The parts of a completed work order cannot be changed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN coalesce(NEW, OLD);
END $$;
CREATE TRIGGER work_order_parts_guard BEFORE INSERT OR UPDATE OR DELETE ON work_order_parts FOR EACH ROW EXECUTE FUNCTION cm_wo_child_guard();
CREATE TRIGGER work_order_parts_stamp BEFORE INSERT OR UPDATE ON work_order_parts FOR EACH ROW EXECUTE FUNCTION cp_stamp();
CREATE TRIGGER work_order_parts_audit AFTER INSERT OR UPDATE OR DELETE ON work_order_parts FOR EACH ROW EXECUTE FUNCTION cp_audit_row();
ALTER TABLE work_order_parts ENABLE ROW LEVEL SECURITY;
CREATE POLICY work_order_parts_tenant ON work_order_parts USING (cp_tenant_only(tenant_id)) WITH CHECK (cp_tenant_only(tenant_id));
REVOKE ALL ON work_order_parts FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE, DELETE ON work_order_parts TO commach_app;

-- a breakdown with GMP impact opens a deviation
ALTER TABLE deviations DROP CONSTRAINT IF EXISTS deviations_kind_check;
ALTER TABLE deviations ADD CONSTRAINT deviations_kind_check CHECK (kind IN ('overdue', 'oot', 'breakdown'));
ALTER TABLE deviations ADD COLUMN work_order_id uuid REFERENCES work_orders(id);

ALTER TABLE email_outbox DROP CONSTRAINT IF EXISTS email_outbox_kind_check;
ALTER TABLE email_outbox ADD CONSTRAINT email_outbox_kind_check
  CHECK (kind IN ('digest', 'escalation', 'reschedule', 'deviation', 'breakdown', 'test'));
