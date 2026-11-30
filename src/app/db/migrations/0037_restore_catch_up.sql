-- Reminders after a restore (ASS-19-A3, ADR 0048).
--
-- `post-restore` marks every open job of a reminder by time whose due time
-- lies before the restore as caught up: its delivery says "nachgeholt" and
-- plans no fallback, so a reminder delivered after the backup comes at most
-- once more. The delivery keeps the mark for the list in My area. The due
-- service reads neither column; its column grants stay as they are.
ALTER TABLE assist.timer_jobs ADD COLUMN caught_up boolean NOT NULL DEFAULT false;
ALTER TABLE assist.reminder_deliveries ADD COLUMN caught_up boolean NOT NULL DEFAULT false;
