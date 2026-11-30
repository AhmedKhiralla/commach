-- When the late work behind an open deviation is done, QA is told at once that the deviation can now be closed.
ALTER TABLE email_outbox DROP CONSTRAINT IF EXISTS email_outbox_kind_check;
ALTER TABLE email_outbox ADD CONSTRAINT email_outbox_kind_check CHECK (kind IN ('digest', 'escalation', 'reschedule', 'deviation', 'test'));
