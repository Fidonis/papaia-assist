-- Back to deliveries without the mark of a restore.
ALTER TABLE assist.reminder_deliveries DROP COLUMN caught_up;
ALTER TABLE assist.timer_jobs DROP COLUMN caught_up;
