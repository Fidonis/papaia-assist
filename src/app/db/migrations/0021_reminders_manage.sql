-- Managing reminders (ASS-18, ASS-20; d&a 2.7 and 2.9).
--
-- A repetition is one short word of the RFC 5545 subset: `none`, `daily`,
-- `weekdays`, `weekly:<days>` (mo..su, comma separated) or `monthly:<day>`.
-- Changing, postponing and cancelling remove the open jobs of a reminder and
-- plan new ones, so assist-api deletes jobs; a retention job deletes an ended
-- reminder after its period.
ALTER TABLE assist.reminders NO FORCE ROW LEVEL SECURITY;
UPDATE assist.reminders SET recurrence = 'none'
 WHERE recurrence NOT IN ('none', 'daily', 'weekdays');
ALTER TABLE assist.reminders FORCE ROW LEVEL SECURITY;
ALTER TABLE assist.reminders DROP CONSTRAINT reminders_recurrence_check;
ALTER TABLE assist.reminders ADD CONSTRAINT reminders_recurrence_check CHECK (recurrence ~
    '^(none|daily|weekdays|weekly:(mo|tu|we|th|fr|sa|su)(,(mo|tu|we|th|fr|sa|su)){0,6}|monthly:([1-9]|[12][0-9]|3[01]))$');

-- A retention job names its reminder in `retires`, without the foreign key:
-- the due service holds the job's row while assist-api deletes the reminder,
-- so the deletion must not reach that row. The due service reads neither
-- column.
ALTER TABLE assist.timer_jobs ALTER COLUMN reminder_id DROP NOT NULL;
ALTER TABLE assist.timer_jobs ADD COLUMN retires uuid;
ALTER TABLE assist.timer_jobs ADD CONSTRAINT timer_jobs_target CHECK (
    (kind = 'retention' AND reminder_id IS NULL AND retires IS NOT NULL)
    OR (kind <> 'retention' AND reminder_id IS NOT NULL AND retires IS NULL));
CREATE INDEX timer_jobs_reminder ON assist.timer_jobs (reminder_id) WHERE fired_at IS NULL;
CREATE INDEX timer_jobs_retires ON assist.timer_jobs (retires) WHERE fired_at IS NULL;
GRANT DELETE ON assist.timer_jobs TO assist_api;
