-- Back to rules on the archive only and a window without the read mark.
REVOKE UPDATE (read_at) ON assist.web_chat_lines FROM assist_api;
DROP INDEX assist.web_chat_lines_unread;
ALTER TABLE assist.web_chat_lines DROP COLUMN read_at;
-- Rules on a run go with their reminders: the earlier version knows no such rule.
ALTER TABLE assist.reminders NO FORCE ROW LEVEL SECURITY;
ALTER TABLE assist.occasions NO FORCE ROW LEVEL SECURITY;
DELETE FROM assist.reminders r USING assist.occasions o
 WHERE o.reminder_id = r.id AND o.operation = 'run_end';
ALTER TABLE assist.occasions FORCE ROW LEVEL SECURITY;
ALTER TABLE assist.reminders FORCE ROW LEVEL SECURITY;
ALTER TABLE assist.occasions DROP CONSTRAINT occasions_operation_check;
ALTER TABLE assist.occasions ADD CONSTRAINT occasions_operation_check
    CHECK (operation = 'search_documents');
