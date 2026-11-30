-- Back to the repetition words of 0018; a rule with days becomes `none`.
REVOKE DELETE ON assist.timer_jobs FROM assist_api;
DROP INDEX assist.timer_jobs_reminder;
DROP INDEX assist.timer_jobs_retires;
DELETE FROM assist.timer_jobs WHERE kind = 'retention';
ALTER TABLE assist.timer_jobs DROP CONSTRAINT timer_jobs_target;
ALTER TABLE assist.timer_jobs DROP COLUMN retires;
ALTER TABLE assist.timer_jobs ALTER COLUMN reminder_id SET NOT NULL;
ALTER TABLE assist.reminders DROP CONSTRAINT reminders_recurrence_check;
ALTER TABLE assist.reminders NO FORCE ROW LEVEL SECURITY;
UPDATE assist.reminders SET recurrence = 'none'
 WHERE recurrence NOT IN ('none', 'daily', 'weekdays');
ALTER TABLE assist.reminders FORCE ROW LEVEL SECURITY;
ALTER TABLE assist.reminders ADD CONSTRAINT reminders_recurrence_check CHECK (recurrence IN
    ('none', 'daily', 'weekdays', 'weekly', 'monthly'));
