-- ComMach: the code a room has in contractors' reports (they often use their own numbering), used to match report rows.
ALTER TABLE room_specs ADD COLUMN alt_code text CHECK (alt_code IS NULL OR length(alt_code) <= 60);
