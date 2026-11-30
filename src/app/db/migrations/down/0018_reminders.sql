-- Back to the state without reminders; the role assist_timer stays without rights.
DELETE FROM assist.stops WHERE scope = 'person';
ALTER TABLE assist.stops DROP CONSTRAINT stops_scope_check;
ALTER TABLE assist.stops ADD CONSTRAINT stops_scope_check CHECK (scope IN
    ('installation', 'channel', 'assistant', 'action', 'grant'));
REVOKE ALL ON SCHEMA assist FROM assist_timer;
DROP TABLE assist.inlet_seen;
DROP TABLE assist.reminder_deliveries;
DROP TABLE assist.timer_jobs;
DROP TABLE assist.reminders;
