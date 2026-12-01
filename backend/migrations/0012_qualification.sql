-- ComMach: utilities and cleanroom requalification.
--   A third kind of work besides calibration and preventive maintenance. A qualification protocol is a template
--   (kind 'qualification') whose tests say what is measured, on which level (the system itself, the rooms it serves,
--   their terminal filters, equipment such as LAF units, or points of use), at how many locations, and the acceptance
--   criteria: fixed, by room grade, or from the room's design data. A qualification task holds one result row per
--   test x subject x location; ComMach evaluates them.

ALTER TABLE templates DROP CONSTRAINT templates_kind_check;
ALTER TABLE templates ADD CONSTRAINT templates_kind_check CHECK (kind IN ('calibration', 'pm', 'qualification'));
ALTER TABLE schedules DROP CONSTRAINT schedules_kind_check;
ALTER TABLE schedules ADD CONSTRAINT schedules_kind_check CHECK (kind IN ('calibration', 'pm', 'qualification'));
ALTER TABLE tasks DROP CONSTRAINT tasks_kind_check;
ALTER TABLE tasks ADD CONSTRAINT tasks_kind_check CHECK (kind IN ('calibration', 'pm', 'qualification'));
ALTER TABLE plans DROP CONSTRAINT plans_kind_check;
ALTER TABLE plans ADD CONSTRAINT plans_kind_check CHECK (kind IN ('calibration', 'pm', 'qualification'));

-- What a protocol is written for.
ALTER TABLE templates ADD COLUMN system_type text CHECK (system_type IN ('hvac', 'laf', 'compressed_air', 'nitrogen', 'gas',
                                                                         'pure_steam', 'mapping', 'other'));

-- The part an asset plays in qualification, from its class.
ALTER TABLE asset_classes ADD COLUMN qual_role text CHECK (qual_role IN ('system', 'room', 'filter', 'equipment', 'point'));
ALTER TABLE asset_classes ADD COLUMN qualification_default boolean NOT NULL DEFAULT false;
ALTER TABLE assets ADD COLUMN qualification_required boolean NOT NULL DEFAULT false;

-- Room data used by the acceptance criteria. Rooms are the register's locations of kind 'room'; their grade is
-- locations.cleanroom_grade.
CREATE TABLE room_specs (
  location_id     uuid PRIMARY KEY REFERENCES locations(id),
  tenant_id       uuid NOT NULL REFERENCES tenants(id),
  iso_class_rest  numeric(3,1) CHECK (iso_class_rest BETWEEN 1 AND 9),
  iso_class_op    numeric(3,1) CHECK (iso_class_op BETWEEN 1 AND 9),
  area_m2         numeric CHECK (area_m2 > 0),
  volume_m3       numeric CHECK (volume_m3 > 0),
  unidirectional  boolean NOT NULL DEFAULT false,
  design_ach      numeric CHECK (design_ach > 0),          -- air changes per hour
  design_dp_pa    numeric,                                  -- pressure difference to the reference room
  dp_reference    text,                                     -- the room the pressure is measured against
  temp_low        numeric, temp_high numeric,               -- °C
  rh_low          numeric, rh_high numeric,                 -- %RH
  served_by       uuid REFERENCES assets(id),               -- the air handling unit
  notes           text,
  created_at      timestamptz NOT NULL DEFAULT now(),
  created_by      uuid,
  updated_at      timestamptz NOT NULL DEFAULT now(),
  updated_by      uuid,
  CHECK (temp_low IS NULL OR temp_high IS NULL OR temp_low <= temp_high),
  CHECK (rh_low IS NULL OR rh_high IS NULL OR rh_low <= rh_high)
);
CREATE INDEX room_specs_served_idx ON room_specs (served_by);
CREATE TRIGGER room_specs_stamp BEFORE INSERT OR UPDATE ON room_specs FOR EACH ROW EXECUTE FUNCTION cp_stamp();
CREATE TRIGGER room_specs_audit AFTER INSERT OR UPDATE OR DELETE ON room_specs FOR EACH ROW EXECUTE FUNCTION cp_audit_row();
ALTER TABLE room_specs ENABLE ROW LEVEL SECURITY;
CREATE POLICY room_specs_tenant ON room_specs USING (cp_tenant_only(tenant_id)) WITH CHECK (cp_tenant_only(tenant_id));
REVOKE ALL ON room_specs FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE, DELETE ON room_specs TO commach_app;

-- The tests of a qualification protocol.
CREATE TABLE qual_tests (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id    uuid NOT NULL REFERENCES tenants(id),
  template_id  uuid NOT NULL REFERENCES templates(id),
  seq          integer NOT NULL,
  code         text NOT NULL CHECK (code ~ '^[A-Za-z0-9][A-Za-z0-9._-]{0,19}$'),
  name         text NOT NULL CHECK (length(trim(name)) > 0),
  name_ar      text,
  level        text NOT NULL CHECK (level IN ('system', 'room', 'filter', 'equipment', 'point')),
  state        text CHECK (state IN ('at_rest', 'in_operation')),
  grades       text[] NOT NULL DEFAULT '{}',              -- rooms of these grades only (empty: all)
  unidirectional_only boolean NOT NULL DEFAULT false,     -- rooms or zones with unidirectional airflow only
  locations    text NOT NULL DEFAULT 'one' CHECK (locations IN ('one', 'fixed', 'iso14644', 'free')),
  n_locations  integer CHECK (n_locations BETWEEN 1 AND 500),
  result_type  text NOT NULL DEFAULT 'values' CHECK (result_type IN ('values', 'passfail', 'visual')),
  parameters   jsonb NOT NULL DEFAULT '[]'::jsonb,        -- [{key, name, unit, criteria}]
  evidence     text NOT NULL DEFAULT 'none' CHECK (evidence IN ('none', 'optional', 'required')),
  method_ref   text,                                      -- standard and clause, SOP
  required     boolean NOT NULL DEFAULT true,
  notes        text,
  created_at   timestamptz NOT NULL DEFAULT now(),
  created_by   uuid,
  updated_at   timestamptz NOT NULL DEFAULT now(),
  updated_by   uuid,
  UNIQUE (template_id, seq),
  UNIQUE (template_id, code),
  CHECK (locations <> 'fixed' OR n_locations IS NOT NULL)
);
CREATE INDEX qual_tests_template_idx ON qual_tests (template_id, seq);
-- Tests of an approved protocol are frozen, like calibration points.
CREATE OR REPLACE FUNCTION cm_qual_test_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE st text;
BEGIN
  SELECT status INTO st FROM templates WHERE id = coalesce(NEW.template_id, OLD.template_id);
  IF st IS DISTINCT FROM 'draft' THEN
    RAISE EXCEPTION 'The tests of an approved protocol cannot be changed; make a new version' USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN coalesce(NEW, OLD);
END $$;
CREATE TRIGGER qual_tests_guard BEFORE INSERT OR UPDATE OR DELETE ON qual_tests FOR EACH ROW EXECUTE FUNCTION cm_qual_test_guard();
CREATE TRIGGER qual_tests_stamp BEFORE INSERT OR UPDATE ON qual_tests FOR EACH ROW EXECUTE FUNCTION cp_stamp();
CREATE TRIGGER qual_tests_audit AFTER INSERT OR UPDATE OR DELETE ON qual_tests FOR EACH ROW EXECUTE FUNCTION cp_audit_row();
ALTER TABLE qual_tests ENABLE ROW LEVEL SECURITY;
CREATE POLICY qual_tests_tenant ON qual_tests USING (cp_tenant_only(tenant_id)) WITH CHECK (cp_tenant_only(tenant_id));
REVOKE ALL ON qual_tests FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE, DELETE ON qual_tests TO commach_app;

-- Results: one row per test x subject x location. The subject is an asset (system, filter, equipment, point of use)
-- or a room (location).
CREATE TABLE qual_results (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id   uuid NOT NULL REFERENCES tenants(id),
  task_id     uuid NOT NULL REFERENCES tasks(id),
  test_id     uuid NOT NULL REFERENCES qual_tests(id),
  asset_id    uuid REFERENCES assets(id),
  room_id     uuid REFERENCES locations(id),
  seq         integer NOT NULL CHECK (seq > 0),
  location    text,
  vals        jsonb NOT NULL DEFAULT '{}'::jsonb,        -- {parameter key: number}
  outcome     text CHECK (outcome IN ('pass', 'fail')),  -- pass/fail and visual tests
  file_id     uuid REFERENCES files(id),
  notes       text,
  source      text NOT NULL DEFAULT 'manual' CHECK (source IN ('manual', 'ai', 'demo')),
  created_at  timestamptz NOT NULL DEFAULT now(),
  created_by  uuid,
  updated_at  timestamptz NOT NULL DEFAULT now(),
  updated_by  uuid,
  CHECK ((asset_id IS NULL) <> (room_id IS NULL))
);
CREATE UNIQUE INDEX qual_results_cell ON qual_results (task_id, test_id, coalesce(asset_id, room_id), seq);
CREATE INDEX qual_results_task_idx ON qual_results (task_id);
CREATE TRIGGER qual_results_guard BEFORE INSERT OR UPDATE OR DELETE ON qual_results FOR EACH ROW EXECUTE FUNCTION cm_task_child_guard();
CREATE TRIGGER qual_results_stamp BEFORE INSERT OR UPDATE ON qual_results FOR EACH ROW EXECUTE FUNCTION cp_stamp();
CREATE TRIGGER qual_results_audit AFTER INSERT OR UPDATE OR DELETE ON qual_results FOR EACH ROW EXECUTE FUNCTION cp_audit_row();
ALTER TABLE qual_results ENABLE ROW LEVEL SECURITY;
CREATE POLICY qual_results_tenant ON qual_results USING (cp_tenant_only(tenant_id)) WITH CHECK (cp_tenant_only(tenant_id));
REVOKE ALL ON qual_results FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE, DELETE ON qual_results TO commach_app;

-- Integration events: qualification.planned / .cancelled / .completed.
CREATE OR REPLACE FUNCTION cm_task_event() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE ev text; base text; a record; mins integer;
BEGIN
  base := CASE NEW.kind WHEN 'pm' THEN 'maintenance' WHEN 'qualification' THEN 'qualification' ELSE 'calibration' END;
  IF NEW.status = 'cancelled' THEN
    IF TG_OP = 'UPDATE' AND OLD.status = 'cancelled' THEN RETURN NEW; END IF;
    ev := base || '.cancelled';
  ELSIF NEW.status = 'completed' THEN
    IF TG_OP = 'UPDATE' AND OLD.status = 'completed' THEN RETURN NEW; END IF;
    ev := NEW.kind || '.completed';
  ELSIF TG_OP = 'INSERT' OR NEW.due_date IS DISTINCT FROM OLD.due_date OR NEW.window_start IS DISTINCT FROM OLD.window_start
        OR NEW.window_end IS DISTINCT FROM OLD.window_end OR NEW.status IS DISTINCT FROM OLD.status THEN
    ev := base || '.planned';
  ELSE
    RETURN NEW;
  END IF;
  SELECT code, external_ref INTO a FROM assets WHERE id = NEW.asset_id;
  SELECT est_minutes INTO mins FROM templates WHERE id = NEW.template_id;
  INSERT INTO integration_events (tenant_id, event, entity, record_id, payload)
  VALUES (NEW.tenant_id, ev, 'task', NEW.id, jsonb_build_object(
    'number', NEW.number, 'kind', NEW.kind, 'asset_id', NEW.asset_id, 'asset_code', a.code, 'external_ref', a.external_ref,
    'site_id', NEW.site_id, 'status', NEW.status, 'due_date', NEW.due_date, 'window_start', NEW.window_start,
    'window_end', NEW.window_end, 'duration_minutes', mins, 'performer', NEW.performer, 'performed_date', NEW.performed_date,
    'verdict', NEW.verdict, 'due_by_hours', NEW.due_by_hours));
  RETURN NEW;
END $$;
