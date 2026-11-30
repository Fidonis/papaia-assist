-- Back to the conversation without a row rule; the core no longer reads it.
REVOKE SELECT ON assist.web_chat_lines FROM assist_core;
DROP POLICY web_chat_waiting_person ON assist.web_chat_waiting;
ALTER TABLE assist.web_chat_waiting NO FORCE ROW LEVEL SECURITY;
ALTER TABLE assist.web_chat_waiting DISABLE ROW LEVEL SECURITY;
DROP POLICY web_chat_lines_person ON assist.web_chat_lines;
ALTER TABLE assist.web_chat_lines NO FORCE ROW LEVEL SECURITY;
ALTER TABLE assist.web_chat_lines DISABLE ROW LEVEL SECURITY;
