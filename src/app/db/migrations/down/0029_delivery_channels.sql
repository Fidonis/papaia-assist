-- Back to delivery in the chat window only, without references.
REVOKE UPDATE (status, at) ON assist.reminder_deliveries FROM assist_api;
DELETE FROM assist.reminder_deliveries WHERE status <> 'zugestellt';
DELETE FROM assist.timer_jobs WHERE kind = 'fallback' OR serves IS NOT NULL;
ALTER TABLE assist.reminders DROP COLUMN opened_at;
ALTER TABLE assist.reminders DROP COLUMN refs;
ALTER TABLE assist.timer_jobs DROP COLUMN serves;
