-- ComMach: the accepted pressure-difference range of a room (e.g. design 10 Pa, accepted 5-25 Pa), as contractors'
-- requalification reports judge it. The design value stays for information.
ALTER TABLE room_specs ADD COLUMN dp_min numeric;
ALTER TABLE room_specs ADD COLUMN dp_max numeric;
ALTER TABLE room_specs ADD CONSTRAINT room_specs_dp_range CHECK (dp_min IS NULL OR dp_max IS NULL OR dp_min <= dp_max);
