-- Back to a conversation of person and assistant only: notices go, the ids
-- of their deliveries with them.
DROP TABLE assist.flow_notices;
DELETE FROM assist.web_chat_lines WHERE sender = 'notice';
ALTER TABLE assist.web_chat_lines DROP COLUMN link;
ALTER TABLE assist.web_chat_lines DROP CONSTRAINT web_chat_lines_sender_check;
ALTER TABLE assist.web_chat_lines
    ADD CONSTRAINT web_chat_lines_sender_check CHECK (sender IN ('person', 'assistant'));
