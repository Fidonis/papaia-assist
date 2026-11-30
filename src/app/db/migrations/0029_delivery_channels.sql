-- Delivery by the person's preference (F-ASS-15, ADR 0053).
--
-- A job that runs later than the due time it delivers for (end of the quiet
-- hours, the fallback after the waiting time) names that due time in
-- `serves`; the due service reads neither it nor any other new column.
-- A reminder keeps linked sources as references only, never a title or a
-- content (ASS-17-A1), and when its owner last opened a delivery of it.
ALTER TABLE assist.timer_jobs ADD COLUMN serves timestamptz;
ALTER TABLE assist.reminders ADD COLUMN refs jsonb NOT NULL DEFAULT '[]'::jsonb
    CONSTRAINT reminders_refs_check
    CHECK (jsonb_typeof(refs) = 'array' AND jsonb_array_length(refs) <= 3);
ALTER TABLE assist.reminders ADD COLUMN opened_at timestamptz;
-- A mail is claimed before it goes to the relay, as a row of its own key
-- (`<delivery key>:mail`) and state `versand`; a mail the relay refused is
-- marked `abgewiesen` and may be claimed again. A retry after a lost record
-- therefore never sends a second mail (ASS-16-A1). Only `zugestellt` is a
-- delivery.
GRANT UPDATE (status, at) ON assist.reminder_deliveries TO assist_api;
